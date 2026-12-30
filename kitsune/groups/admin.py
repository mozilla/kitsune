from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.utils import get_deleted_objects
from django.contrib.auth.admin import GroupAdmin as DjangoGroupAdmin
from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.http import HttpResponseBadRequest
from django.utils.text import capfirst
from django.utils.translation import gettext_lazy as _lazy
from treebeard.admin import TreeAdmin
from treebeard.forms import movenodeform_factory

from kitsune.groups.membership import (
    company_organization_ids,
    enterprise_profiles,
    lock_enterprise_hierarchy,
    queue_chat_revocation,
    queue_enterprise_zendesk_sync,
    validate_enterprise_group_memberships,
)
from kitsune.groups.models import GroupProfile
from kitsune.upload.utils import create_image_thumbnail, validate_avatar_size


class GroupProfileAdminForm(movenodeform_factory(GroupProfile)):  # type: ignore[misc]
    def clean_avatar(self):
        avatar = self.cleaned_data.get("avatar")
        if avatar and hasattr(avatar, "size"):
            validate_avatar_size(avatar)
        return avatar

    def clean(self):
        cleaned = super().clean()
        if error := getattr(self, "enterprise_membership_error", None):
            raise forms.ValidationError(error)
        return cleaned

    def save(self, commit=True):
        if self.instance.pk and "group" in self.changed_data:
            using = self.instance._state.db or "default"
            if enterprise_profiles(using).filter(pk=self.instance.pk).exists():
                # Treebeard saves the reassigned group before save_model or its move guard.
                memberships = User.groups.through.objects.using(using)
                old_group_id = self.initial["group"]
                member_ids = memberships.filter(group_id=old_group_id).values_list(
                    "user_id", flat=True
                )
                # The remaining-groups check can't see that new-group members stay in the company.
                staying_ids = memberships.filter(group=self.cleaned_data["group"]).values(
                    "user_id"
                )
                queue_chat_revocation(
                    member_ids.exclude(user_id__in=staying_ids), (old_group_id,), using=using
                )
                queue_enterprise_zendesk_sync(
                    member_ids,
                    using=using,
                    removed_organization_ids=company_organization_ids(
                        (old_group_id,), using=using
                    ),
                )
        reference_node = self.cleaned_data.get("treebeard_ref_node")
        position = self.cleaned_data.get("treebeard_position")
        if (
            self.instance._state.adding
            and reference_node is not None
            and position in ("left", "right", "sorted-sibling")
        ):
            # Treebeard's temporary child placement can violate company membership.
            self.cleaned_data.pop("treebeard_ref_node")
            self.cleaned_data.pop("treebeard_position")
            self.instance = self._meta.model.objects.add_sibling(
                reference_node, pos=position, instance=self.instance
            )
            self.instance.refresh_from_db()
            return forms.ModelForm.save(self, commit=commit)
        return super().save(commit=commit)


class GroupProfileAdmin(TreeAdmin):
    form = GroupProfileAdminForm
    list_display = ["slug", "group", "visibility", "depth", "numchild"]
    list_filter = ["visibility"]
    raw_id_fields = ["leaders"]
    search_fields = ["slug", "group__name"]

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        if request.method == "POST":
            try:
                with lock_enterprise_hierarchy(exclusive=True):
                    return super().changeform_view(request, object_id, form_url, extra_context)
            except ValidationError as error:
                # Treebeard saves before moving; roll back before rebinding the form.
                request.enterprise_membership_error = error
        return super().changeform_view(request, object_id, form_url, extra_context)

    def move_node(self, request):
        try:
            with lock_enterprise_hierarchy(exclusive=True):
                return super().move_node(request)
        except ValidationError as error:
            message = " ".join(error.messages)
            messages.error(request, message)
            return HttpResponseBadRequest(message)

    def get_deleted_objects(self, objs, request):
        profiles = GroupProfile.objects.filter(pk__in=[profile.pk for profile in objs])
        own_groups = list(profiles.enterprise_groups())
        # The own groups list their profiles, through the cascade.
        return add_subgroups_to_deleted_objects(
            super().get_deleted_objects(profiles.exclude(group__in=own_groups), request),
            profiles,
            request,
            self.admin_site,
            own_groups=own_groups,
        )

    def delete_model(self, request, obj):
        self.delete_queryset(request, GroupProfile.objects.filter(pk=obj.pk))

    def delete_queryset(self, request, queryset):
        """Delete companies and departments along with their Groups; other Groups are kept."""
        with lock_enterprise_hierarchy(exclusive=True):
            profiles = GroupProfile.objects.filter(
                pk__in=list(queryset.values_list("pk", flat=True))
            )
            group_ids = list(profiles.enterprise_groups().values_list("pk", flat=True))
            # Deleting a Group deletes its profiles and subgroups too.
            Group.objects.filter(pk__in=group_ids).delete()
            profiles.delete()

    def get_readonly_fields(self, request, obj=None):
        """Make visibility, visible_to_groups, and isolation_enabled read-only for subgroups."""
        readonly = list(super().get_readonly_fields(request, obj))

        if obj and not obj.is_root():
            if "visibility" not in readonly:
                readonly.append("visibility")
            if "visible_to_groups" not in readonly:
                readonly.append("visible_to_groups")
            if "isolation_enabled" not in readonly:
                readonly.append("isolation_enabled")

        return readonly

    def get_form(self, request, obj=None, **kwargs):
        """Add help text for visibility, visible_to_groups, and isolation_enabled fields."""
        # Since these fields can be read-only, this must happen before the super() call.
        help_texts = kwargs.setdefault("help_texts", {})

        if obj and not obj.is_root():
            help_texts["visibility"] = (
                "Visibility is inherited from the parent and cannot be changed. "
                "To change, update the root group."
            )
            help_texts["visible_to_groups"] = (
                "Groups with view-only access are inherited from the parent and cannot "
                "be changed. To change, update the root group."
            )
            help_texts["isolation_enabled"] = (
                "Isolation is controlled by the root group and cannot be changed here. "
                "To change, update the root group."
            )
        else:
            help_texts["visibility"] = (
                "Who can see this group. Children automatically inherit parent's visibility. "
                "Changing this will update all descendants in the tree."
            )
            help_texts["visible_to_groups"] = (
                "Groups with view-only access to this group (for auditing/compliance). "
                "All descendants will automatically inherit these settings."
            )
            help_texts["isolation_enabled"] = (
                "When enabled, members can only see their own hierarchy. "
                "This setting applies to the entire tree — subgroups always inherit it from here."
            )

        form = super().get_form(request, obj, **kwargs)
        form.enterprise_membership_error = getattr(request, "enterprise_membership_error", None)
        return form

    def save_model(self, request, obj, form, change):
        """Process avatar upload to resize and convert to PNG."""
        if ("avatar" in form.changed_data) and (uploaded_file := form.cleaned_data.get("avatar")):
            content = create_image_thumbnail(uploaded_file, settings.AVATAR_SIZE)
            obj.avatar.save(f"{uploaded_file.name}.png", content, save=False)

        super().save_model(request, obj, form, change)
        if "group" in form.changed_data:
            if change and obj.support_contracts.exists():
                raise ValidationError(
                    _lazy("Companies with support contracts cannot change their group."),
                    code="contracted_company",
                )
            validate_enterprise_group_memberships(obj)

    def save_related(self, request, form, formsets, change):
        """
        Save related objects.

        For child nodes, skip saving "visible_to_groups" since it's inherited
        from the parent via signals. Ensure all leaders are also members.
        Ensure root nodes always have at least one leader.
        """
        # For children, prevent the form from overwriting the value of the
        # "visible_to_groups" that was inherited via the "post_save" signal.
        if form.instance and not form.instance.is_root():
            form.cleaned_data.pop("visible_to_groups", None)

        super().save_related(request, form, formsets, change)

        if form.instance.is_root() and form.instance.leaders.count() == 0:
            raise forms.ValidationError(
                "Root groups must have at least one leader. Please assign a leader before saving."
            )
        # Unchanged leaders send no signal when the profile moves to another group.
        form.instance.group.user_set.add(*form.instance.leaders.all())


def add_subgroups_to_deleted_objects(
    deleted, profiles, request, admin_site, listed_groups=(), own_groups=()
):
    """
    Add to a delete confirmation page what deleting these profiles also deletes.
    """
    to_delete, model_count, perms_needed, protected = deleted
    groups = [*own_groups, *profiles.subgroup_groups()]
    if groups:
        more_to_delete, _, more_perms_needed, more_protected = get_deleted_objects(
            groups, request, admin_site
        )
        to_delete.extend(more_to_delete)
        perms_needed.update(more_perms_needed)
        protected.extend(more_protected)
    # Profiles of the listed groups are already on the page, through the cascade.
    kept_group_profiles = (
        profiles.descendants().exclude(group__in=groups).exclude(group__in=listed_groups)
    )
    verbose_name = capfirst(GroupProfile._meta.verbose_name)
    to_delete.extend(f"{verbose_name}: {profile}" for profile in kept_group_profiles)
    return to_delete, model_count, perms_needed, protected


class GroupAdmin(DjangoGroupAdmin):
    def get_deleted_objects(self, objs, request):
        return add_subgroups_to_deleted_objects(
            super().get_deleted_objects(objs, request),
            GroupProfile.objects.filter(group__in=objs),
            request,
            self.admin_site,
            listed_groups=objs,
        )


admin.site.register(GroupProfile, GroupProfileAdmin)
admin.site.unregister(Group)
admin.site.register(Group, GroupAdmin)
