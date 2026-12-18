import json

from django import forms
from django.template.loader import render_to_string
from django.utils.translation import gettext_lazy as _lazy

from kitsune.products.models import Product, Topic
from kitsune.wiki.models import Document


class TopicsWidget(forms.widgets.SelectMultiple):
    """A widget to render topics and their subtopics as checkboxes."""

    def set_topic_attributes(self, topic, selected_topics, topic_subtopics, product_ids):
        topic.checked = str(topic.id) in selected_topics
        topic.products_as_json = json.dumps(product_ids.get(topic.id, []))
        topic.my_subtopics = topic_subtopics.get(topic.id, [])
        for subtopic in topic.my_subtopics:
            self.set_topic_attributes(subtopic, selected_topics, topic_subtopics, product_ids)

    def render(self, name, value, attrs=None, renderer=None):
        selected_topics = set(map(str, value or []))
        topics_and_subtopics = Topic.active.prefetch_related("products").select_related("parent")

        topic_subtopics = {}
        product_ids = {}
        topics = []

        for topic in topics_and_subtopics:
            if topic.parent_id is None:
                topics.append(topic)
            else:
                topic_subtopics.setdefault(topic.parent_id, []).append(topic)

            product_ids[topic.id] = [str(id) for id in topic.products.values_list("id", flat=True)]

        for topic in topics:
            self.set_topic_attributes(topic, selected_topics, topic_subtopics, product_ids)

        return render_to_string(
            "wiki/includes/topics_widget.html",
            {
                "topics": topics,
                "name": name,
            },
        )


class ProductsWidget(forms.widgets.SelectMultiple):
    """A widget to render the products as checkboxes."""

    def render(self, name, value, attrs=None, renderer=None):
        selected_products = set(map(str, value or []))
        products = Product.active.prefetch_related("m2m_topics")

        for product in products:
            product.checked = str(product.id) in selected_products
            product.topics_as_json = json.dumps(
                list(map(str, product.m2m_topics.values_list("id", flat=True)))
            )

        return render_to_string(
            "wiki/includes/products_widget.html",
            {
                "products": products,
                "name": name,
            },
        )


class RelatedDocumentsWidget(forms.widgets.SelectMultiple):
    """A widget to render the related documents list and search field."""

    def render(self, name, value, attrs=None, renderer=None):
        related_documents = (
            Document.objects.filter(id__in=value).values("pk", "title")
            if value
            else Document.objects.none()
        )

        return render_to_string(
            "wiki/includes/related_docs_widget.html", {"related_documents": related_documents}
        )


class AudiencesWidget(forms.SelectMultiple):
    """Knowledge base picker that groups options into public and private and marks each one."""

    public_label = _lazy("Public")
    private_label = _lazy("Private")

    def use_required_attribute(self, initial):
        # Tom Select hides this <select>, so the browser would block the submit with an error
        # nobody can see. Let the server reject an empty selection and show its message instead.
        return False

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        if audience := getattr(value, "instance", None):
            option["attrs"]["data-public"] = "true" if audience.is_public else "false"
        return option

    def optgroups(self, name, value, attrs=None):
        public, private = [], []
        for _group, options, _index in super().optgroups(name, value, attrs):
            for option in options:
                is_public = option["attrs"].get("data-public") == "true"
                (public if is_public else private).append(option)
        groups = ((self.public_label, public), (self.private_label, private))
        return [
            (label, options, index) for index, (label, options) in enumerate(groups) if options
        ]
