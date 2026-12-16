from django import forms
from django.contrib import admin
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _lazy

from kitsune.customercare.models import (
    CompanyIdentity,
    SupportTicket,
)
from kitsune.groups.membership import lock_enterprise_hierarchy
from kitsune.groups.models import GroupProfile
from kitsune.products.admin import lock_contract_company
from kitsune.sumo.utils import PrettyJSONEncoder


class SupportTicketForm(forms.ModelForm):
    zendesk_tags = forms.JSONField(
        initial=list,
        required=False,
        encoder=PrettyJSONEncoder,
    )

    class Meta:
        model = SupportTicket
        fields = "__all__"


class SupportTicketAdmin(admin.ModelAdmin):
    form = SupportTicketForm
    list_display = (
        "id",
        "subject",
        "email",
        "product",
        "status_badge",
        "zendesk_ticket_id",
        "created",
    )
    list_display_links = ("id", "subject")
    list_filter = ("submission_status", "product", "created")
    search_fields = ("subject", "description", "email", "zendesk_ticket_id")
    readonly_fields = ("created", "zendesk_ticket_id", "origin", "coverage", "accepted_context")
    date_hierarchy = "created"
    ordering = ("-created",)
    raw_id_fields = ("user",)

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related("product", "user")

    @admin.display(description="Status")
    def status_badge(self, obj):
        colors = {
            SupportTicket.STATUS_PENDING: "#f0ad4e",
            SupportTicket.STATUS_SENT: "#5cb85c",
            SupportTicket.STATUS_FLAGGED: "#d9534f",
            SupportTicket.STATUS_REJECTED: "#777",
        }
        color = colors.get(obj.submission_status, "#777")
        return format_html(
            '<span style="color: {}; font-weight: bold;">{}</span>',
            color,
            obj.get_submission_status_display(),
        )


admin.site.register(SupportTicket, SupportTicketAdmin)


class CompanyIdentityAdmin(admin.ModelAdmin):
    list_display = ("group_profile", "salesforce_account_id", "external_id", "zendesk_id")
    list_select_related = ("group_profile__group",)
    search_fields = ("group_profile__slug", "group_profile__group__name", "salesforce_account_id")

    def get_fields(self, request, obj=None):
        if obj is None:
            return ("group_profile", "salesforce_account_id")
        return ("group_profile", "external_id", "zendesk_id", "salesforce_account_id")

    def get_readonly_fields(self, request, obj=None):
        return ("group_profile", "external_id", "zendesk_id") if obj else ()

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "group_profile":
            kwargs["queryset"] = (
                GroupProfile.objects.enterprise().filter(depth=2).select_related("group")
            )
            kwargs["label"] = _lazy("Company")
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    # Only this page refuses: the row holds the customer ID, but a company's delete cascades.
    def has_delete_permission(self, request, obj=None):
        url_name = getattr(request.resolver_match, "url_name", None) or ""
        own_page = url_name.startswith("customercare_companyidentity_")
        return not own_page and super().has_delete_permission(request, obj)

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        if request.method != "POST":
            return super().changeform_view(request, object_id, form_url, extra_context)
        with lock_enterprise_hierarchy():
            if object_id is None:
                lock_contract_company(request.POST.get("group_profile"))
            return super().changeform_view(request, object_id, form_url, extra_context)

    def save_model(self, request, obj, form, change):
        if change:
            # A Zendesk sync can set zendesk_id while this form is open.
            obj.save(update_fields=["salesforce_account_id"])
        else:
            super().save_model(request, obj, form, change)


admin.site.register(CompanyIdentity, CompanyIdentityAdmin)
