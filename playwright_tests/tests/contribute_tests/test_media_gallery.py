import re

import allure
import pytest
from playwright.sync_api import Page, expect
from pytest_check import check

from playwright_tests.core.utilities import Utilities
from playwright_tests.messages.contribute_messages.con_tools.media_gallery_messages import (
    MediaGalleryMessages,
)
from playwright_tests.messages.homepage_messages import HomepageMessages
from playwright_tests.pages.sumo_pages import SumoPages


# C891382, C2266243, C957188, C891370
@pytest.mark.mediaGalleryTests
@pytest.mark.parametrize("user", [None, 'simple_user', 'admin'])
def test_media_gallery_edit_permissions(page: Page, create_user_factory, user):
    utilities = Utilities(page)
    sumo_pages = SumoPages(page)
    test_user = create_user_factory(groups=["forum-contributors"])
    test_user_two = create_user_factory(groups=["Content Moderators", "forum-contributors"])
    media_title = utilities.generate_unique_title()
    media_description = f"Automation test description{utilities.generate_random_number(1, 1000)}"

    with allure.step("Signing in with a content moderator account and uploading an image to the "
                     "media gallery"):
        utilities.start_existing_session(cookies=test_user_two)
        sumo_pages.top_navbar.click_on_media_gallery_option()
        sumo_pages.add_kb_media_flow.add_new_media_file_to_gallery(title=media_title,
                                                                   description=media_description)
        image_preview_url = utilities.get_page_url()
        sumo_pages.top_navbar.click_on_sumo_nav_logo()

    with allure.step("Signing in with a different contributor user account"):
        if user == "simple_user":
            utilities.start_existing_session(cookies=test_user)
        elif user is None:
            utilities.delete_cookies()

    def verify_no_access(sub_path):
        """A signed-out user is sent to the auth page; a signed-in non-owner gets a 403."""
        if user is None:
            utilities.navigate_to_link(image_preview_url + sub_path)
            expect(sumo_pages.auth_page.auth_page_section).to_be_visible()
        else:
            # navigate_to_link already retries on a 502 and returns the final response, so a
            # transient gateway error is retried instead of being asserted against.
            response = utilities.navigate_to_link(image_preview_url + sub_path)
            assert response is not None and response.status == 403

    with check, allure.step("Verifying that both the 'Delete this image' and 'Edit this image' "
                            "buttons are not available"):
        utilities.navigate_to_link(image_preview_url)
        if user is None or user == "simple_user":
            expect(sumo_pages.media_gallery.edit_this_image_button).to_be_hidden()
            expect(sumo_pages.media_gallery.delete_this_image_button).to_be_hidden()

            with check, allure.step("Navigating to the /edit page and verifying that the user "
                                    "cannot access it"):
                verify_no_access("/edit")

            with check, allure.step("Navigating to the /delete page and verifying that the user "
                                    "cannot access it"):
                verify_no_access("/delete")
        else:
            expect(sumo_pages.media_gallery.edit_this_image_button).to_be_visible()
            expect(sumo_pages.media_gallery.delete_this_image_button).to_be_visible()

# C891369
@pytest.mark.mediaGalleryTests
def test_cancelling_a_media_upload_does_not_upload_the_file(page: Page, create_user_factory):
    utilities = Utilities(page)
    sumo_pages = SumoPages(page)
    test_user = create_user_factory(groups=["forum-contributors"])
    media_title = utilities.generate_unique_title()
    media_description = f"Automation test description{utilities.generate_random_number(1, 1000)}"

    with allure.step("Signing in with a contributor account and navigating to the media gallery"):
        utilities.start_existing_session(cookies=test_user)
        sumo_pages.top_navbar.click_on_media_gallery_option()

    with allure.step("Opening the 'Upload a New Media File' panel, adding a media file, filling "
                     "in the title and description fields and clicking on the 'Cancel' button"):
        sumo_pages.add_kb_media_flow.add_new_media_file_to_gallery(
            title=media_title, description=media_description, submit=False)

    with allure.step("Searching for the media file and verifying that it was not uploaded"):
        sumo_pages.media_gallery.fill_search_media_gallery_searchbox_input_field(media_title)
        sumo_pages.media_gallery.click_on_media_gallery_searchbox_search_button()
        expect(sumo_pages.media_gallery.media_file(media_title)).to_be_hidden()


# C2266242
@pytest.mark.mediaGalleryTests
def test_signed_out_users_are_unable_to_upload_media_in_gallery(page:Page):
    sumo_pages = SumoPages(page)
    utilities = Utilities(page)

    with allure.step("Navigating to the media gallery page and verifying that the upload "
                     "button is not displayed"):
        utilities.navigate_to_link(utilities.different_endpoints["media_gallery"])
        expect(sumo_pages.media_gallery.upload_media_button).to_be_hidden()


#  C891384
@pytest.mark.mediaGalleryTests
def test_media_gallery_pagination(page: Page, create_user_factory):
    utilities = Utilities(page)
    sumo_pages = SumoPages(page)
    test_user = create_user_factory(groups=["forum-contributors"])
    media_title = utilities.generate_unique_title()
    media_description = f"Automation test description{utilities.generate_random_number(1, 1000)}"

    with allure.step("Signing in with a contributor account and navigating to the media gallery"):
        utilities.start_existing_session(cookies=test_user)
        sumo_pages.top_navbar.click_on_media_gallery_option()

    with allure.step("Verifying that the media gallery pagination is displayed and that we are "
                     "on the first pagination page"):
        expect(sumo_pages.media_gallery.pagination_section).to_be_visible()
        expect(sumo_pages.media_gallery.selected_pagination_page).to_have_text("1")
        first_page_images = sumo_pages.media_gallery.get_displayed_media_files_links()

    # The gallery is ordered newest-first and other media gallery tests upload/delete images in
    # parallel, so a page's exact contents can shift between reads. We therefore assert that each
    # page introduces images that were not on the page we just navigated away from. This holds
    # regardless of concurrent uploads/deletions (a page's fresh items can never have appeared on
    # the previous page) and avoids the flakiness of exact set comparisons.
    with check, allure.step("Clicking on the 'Next' pagination button and verifying that a new "
                            "set of images is displayed on the second page"):
        sumo_pages.media_gallery.click_on_the_next_pagination_page()
        expect(sumo_pages.media_gallery.selected_pagination_page).to_have_text("2")
        second_page_images = sumo_pages.media_gallery.get_displayed_media_files_links()
        assert set(second_page_images) - set(first_page_images), (
            "The second pagination page is not displaying a new set of images")

    with check, allure.step("Clicking on the 'Previous' pagination button and verifying that we "
                            "are navigated back to the first page with a new set of images"):
        sumo_pages.media_gallery.click_on_the_previous_pagination_page()
        expect(sumo_pages.media_gallery.selected_pagination_page).to_have_text("1")
        first_page_images_revisited = sumo_pages.media_gallery.get_displayed_media_files_links()
        assert set(first_page_images_revisited) - set(second_page_images), (
            "The first pagination page is not displaying a new set of images")

    with check, allure.step("Clicking on the second pagination page number and verifying that a "
                            "new set of images is displayed"):
        sumo_pages.media_gallery.click_on_a_pagination_page(2)
        expect(sumo_pages.media_gallery.selected_pagination_page).to_have_text("2")
        second_page_images_revisited = sumo_pages.media_gallery.get_displayed_media_files_links()
        assert set(second_page_images_revisited) - set(first_page_images_revisited), (
            "The second pagination page is not displaying a new set of images")

    with allure.step("Uploading a new media file to the gallery"):
        sumo_pages.add_kb_media_flow.add_new_media_file_to_gallery(
            title=media_title, description=media_description)

    with check, allure.step("Navigating back to the media gallery and verifying that the newly "
                            "uploaded image is displayed inside the first pagination page"):
        sumo_pages.top_navbar.click_on_media_gallery_option()
        expect(sumo_pages.media_gallery.selected_pagination_page).to_have_text("1")
        expect(sumo_pages.media_gallery.media_file(media_title)).to_be_visible()


# The server-side limit (settings.IMAGE_MAX_FILESIZE) and the client-side check in gallery.js.
IMAGE_MAX_FILESIZE = 10485760  # 10MB, in bytes
IMAGE_TOO_LARGE_MESSAGE = "Image too large. Please select a smaller image file."


# C1811690
@pytest.mark.mediaGalleryTests
def test_image_under_size_limit_can_be_uploaded(page: Page, create_user_factory):
    utilities = Utilities(page)
    sumo_pages = SumoPages(page)
    test_user = create_user_factory(groups=["forum-contributors"])
    media_title = utilities.generate_unique_title()
    media_description = f"Automation test description{utilities.generate_random_number(1, 1000)}"

    with allure.step("Signing in with a contributor account and navigating to the media gallery"):
        utilities.start_existing_session(cookies=test_user)
        sumo_pages.top_navbar.click_on_media_gallery_option()

    with allure.step("Generating a small (well under 10MB) in-memory image and uploading it to "
                     "the media gallery"):
        small_image = utilities.generate_in_memory_image()
        assert len(small_image) < IMAGE_MAX_FILESIZE
        sumo_pages.add_kb_media_flow.add_new_media_file_to_gallery(
            title=media_title, description=media_description, image_bytes=small_image)

    with check, allure.step("Verifying that the upload succeeded and landed on the image preview "
                            "page for the newly uploaded image"):
        expect(sumo_pages.media_gallery.image_heading).to_have_text(media_title)

    with check, allure.step("Searching for the uploaded image in the gallery and verifying that "
                            "it is listed"):
        sumo_pages.top_navbar.click_on_media_gallery_option()
        sumo_pages.media_gallery.fill_search_media_gallery_searchbox_input_field(media_title)
        sumo_pages.media_gallery.click_on_media_gallery_searchbox_search_button()
        expect(sumo_pages.media_gallery.media_file(media_title)).to_be_visible()


# C1811691
@pytest.mark.mediaGalleryTests
def test_image_over_size_limit_cannot_be_uploaded(page: Page, create_user_factory):
    utilities = Utilities(page)
    sumo_pages = SumoPages(page)
    test_user = create_user_factory(groups=["forum-contributors"])
    media_title = utilities.generate_unique_title()

    with allure.step("Signing in with a contributor account and navigating to the media gallery"):
        utilities.start_existing_session(cookies=test_user)
        sumo_pages.top_navbar.click_on_media_gallery_option()

    with allure.step("Opening the 'Upload a New Media File' panel and selecting an in-memory "
                     "image that exceeds the 10MB limit"):
        oversized_image = utilities.generate_in_memory_image(
            min_size_bytes=IMAGE_MAX_FILESIZE + 1024)
        assert len(oversized_image) > IMAGE_MAX_FILESIZE
        sumo_pages.media_gallery.click_on_upload_a_new_media_file_button()
        utilities.upload_file(
            sumo_pages.media_gallery.upload_modal_browse_button,
            file_buffer=oversized_image,
            file_name=f"{media_title}.png")

    with check, allure.step("Verifying that the 'Image too large' error message is displayed and "
                            "that no image preview is rendered"):
        expect(sumo_pages.media_gallery.upload_modal_file_details).to_contain_text(
            IMAGE_TOO_LARGE_MESSAGE)
        expect(sumo_pages.media_gallery.upload_modal_image_preview).to_be_hidden()


# C2266244
@pytest.mark.mediaGalleryTests
@pytest.mark.parametrize("upload_origin", ["en-US", "de"])
def test_image_is_only_displayed_in_the_locale_it_was_uploaded_in(
        page: Page, create_user_factory, upload_origin):
    utilities = Utilities(page)
    sumo_pages = SumoPages(page)
    test_user = create_user_factory(groups=["forum-contributors"])
    media_title = utilities.generate_unique_title()
    media_description = f"Automation test description{utilities.generate_random_number(1, 1000)}"
    en_us_gallery = utilities.different_endpoints["media_gallery"]
    de_gallery = en_us_gallery.replace("/en-US/", "/de/")

    with allure.step("Signing in with a contributor account"):
        utilities.start_existing_session(cookies=test_user)

    if upload_origin == "en-US":
        with allure.step("From the en-US media gallery, uploading an image and assigning it the "
                         "German (de) locale via the upload modal's locale dropdown"):
            utilities.navigate_to_link(en_us_gallery)
            sumo_pages.add_kb_media_flow.add_new_media_file_to_gallery(
                title=media_title, description=media_description, locale="de")
    else:
        with allure.step("Uploading an image directly from the German (de) media gallery, which "
                         "defaults the image locale to German"):
            utilities.navigate_to_link(de_gallery)
            sumo_pages.add_kb_media_flow.add_new_media_file_to_gallery(
                title=media_title, description=media_description)

    with check, allure.step("Searching the German media gallery and verifying that the image is "
                            "displayed there"):
        utilities.navigate_to_link(de_gallery)
        sumo_pages.media_gallery.fill_search_media_gallery_searchbox_input_field(media_title)
        sumo_pages.media_gallery.click_on_media_gallery_searchbox_search_button()
        expect(sumo_pages.media_gallery.media_file(media_title)).to_be_visible()

    with check, allure.step("Searching the en-US media gallery and verifying that the image is "
                            "not displayed there"):
        utilities.navigate_to_link(en_us_gallery)
        sumo_pages.media_gallery.fill_search_media_gallery_searchbox_input_field(media_title)
        sumo_pages.media_gallery.click_on_media_gallery_searchbox_search_button()
        expect(sumo_pages.media_gallery.media_file(media_title)).to_be_hidden()


# C2266244
@pytest.mark.mediaGalleryTests
def test_en_us_image_is_not_displayed_in_a_non_en_us_locale_gallery(page: Page,
                                                                    create_user_factory):
    utilities = Utilities(page)
    sumo_pages = SumoPages(page)
    test_user = create_user_factory(groups=["forum-contributors"])
    media_title = utilities.generate_unique_title()
    media_description = f"Automation test description{utilities.generate_random_number(1, 1000)}"
    en_us_gallery = utilities.different_endpoints["media_gallery"]
    de_gallery = en_us_gallery.replace("/en-US/", "/de/")

    with allure.step("Signing in with a contributor account and uploading an image from the "
                     "en-US media gallery (the image defaults to the en-US locale)"):
        utilities.start_existing_session(cookies=test_user)
        utilities.navigate_to_link(en_us_gallery)
        sumo_pages.add_kb_media_flow.add_new_media_file_to_gallery(
            title=media_title, description=media_description)

    with check, allure.step("Searching the en-US media gallery and verifying that the image is "
                            "displayed there"):
        utilities.navigate_to_link(en_us_gallery)
        sumo_pages.media_gallery.fill_search_media_gallery_searchbox_input_field(media_title)
        sumo_pages.media_gallery.click_on_media_gallery_searchbox_search_button()
        expect(sumo_pages.media_gallery.media_file(media_title)).to_be_visible()

    with check, allure.step("Searching the German (non en-US) media gallery and verifying that "
                            "the image is not displayed there"):
        utilities.navigate_to_link(de_gallery)
        sumo_pages.media_gallery.fill_search_media_gallery_searchbox_input_field(media_title)
        sumo_pages.media_gallery.click_on_media_gallery_searchbox_search_button()
        expect(sumo_pages.media_gallery.media_file(media_title)).to_be_hidden()


# C2663905
@pytest.mark.mediaGalleryTests
@pytest.mark.parametrize("user", ["forum_contributor", "non_contributor", None])
def test_contributor_tools_side_navbar(page: Page, create_user_factory, user):
    utilities = Utilities(page)
    sumo_pages = SumoPages(page)
    common_web_elements = sumo_pages.common_web_elements
    media_gallery_url = utilities.different_endpoints["media_gallery"]
    contributor_tools = ["Knowledge base dashboards", "Guides", "Templates", "Image gallery",
                         "Recent revisions", "Community hub", "Locales", "Locale metrics",
                         "Aggregated metrics"]

    with allure.step("Signing in with the parametrized user account (if any) and navigating to "
                     "the media gallery"):
        if user == "forum_contributor":
            utilities.start_existing_session(
                cookies=create_user_factory(groups=["forum-contributors"]))
        elif user == "non_contributor":
            utilities.start_existing_session(cookies=create_user_factory())
        utilities.navigate_to_link(media_gallery_url)

    if user is None:
        with allure.step("Verifying that the 'Contributor tools' side navbar is not displayed "
                         "for signed-out users"):
            expect(common_web_elements.contributor_tools_side_navbar).to_be_hidden()
        return

    with allure.step("Verifying that the 'Contributor tools' side navbar is displayed"):
        expect(common_web_elements.contributor_tools_side_navbar).to_be_visible()
        expect(common_web_elements.contributor_tools_side_navbar_heading).to_have_text(
            "Contributor tools")

    with check, allure.step("Verifying that the 'Image gallery' option is highlighted by default "
                            "when landing on the media gallery page"):
        expect(common_web_elements.contributor_tools_side_navbar_selected_option).to_have_text(
            "Image gallery")

    with allure.step("Expanding the collapsible 'Show More' section of the side navbar"):
        common_web_elements.click_on_contributor_tools_side_navbar_show_more_button()

    with check, allure.step("Verifying that all the 'Contributor tools' options are displayed"):
        for option in contributor_tools:
            expect(common_web_elements.contributor_tools_side_navbar_option(option)
                   ).to_be_visible()

    if user == "forum_contributor":
        for option in contributor_tools:
            with check, allure.step(f"Clicking on the '{option}' option and verifying that it "
                                    f"successfully navigates to its page (status < 400)"):
                utilities.navigate_to_link(media_gallery_url)
                common_web_elements.click_on_contributor_tools_side_navbar_show_more_button()
                response = utilities.click_and_wait_for_navigation(
                    lambda: common_web_elements
                    .click_on_a_contributor_tools_side_navbar_option(option))
                assert response is not None and response.status < 400, (
                    f"The '{option}' option returned a status of "
                    f"{response.status if response else 'no response'}")


# C4565361
@pytest.mark.mediaGalleryTests
def test_upload_knowledge_base_picker_lists_public_and_private_knowledge_bases(
        page: Page, create_user_factory, knowledge_base_factory):
    utilities = Utilities(page)
    sumo_pages = SumoPages(page)
    staff_user = create_user_factory(groups=["Staff"])

    with allure.step("Creating two private knowledge bases"):
        private_knowledge_bases = [
            knowledge_base_factory.create([knowledge_base["group"]])
            for knowledge_base in utilities.kb_article_test_data["restricted_knowledge_bases"]
        ]

    with allure.step("Signing in with a staff account and navigating to the image gallery"):
        utilities.start_existing_session(cookies=staff_user)
        utilities.navigate_to_link(utilities.different_endpoints["media_gallery"])

    with allure.step("Clicking on the 'Upload' button and on the 'Who can see this image' "
                     "picker"):
        sumo_pages.media_gallery.click_on_upload_a_new_media_file_button()
        sumo_pages.media_gallery.click_on_upload_modal_knowledge_base_picker()

    with check, allure.step("Verifying that the public option is listed inside the picker"):
        assert (MediaGalleryMessages.PUBLIC_KNOWLEDGE_BASE_OPTION in
                sumo_pages.media_gallery.get_upload_modal_public_knowledge_base_options())

    with check, allure.step("Verifying that all the private knowledge bases are listed inside "
                            "the picker"):
        listed = sumo_pages.media_gallery.get_upload_modal_private_knowledge_base_options()
        missing = [name for name in private_knowledge_bases if name not in listed]
        assert not missing, f"Private knowledge bases missing from the picker: {missing}"


# C4565362
@pytest.mark.mediaGalleryTests
def test_contributors_outside_private_knowledge_bases_upload_to_the_public_gallery(
        page: Page, create_user_factory, knowledge_base_factory):
    utilities = Utilities(page)
    sumo_pages = SumoPages(page)
    test_user = create_user_factory(groups=["forum-contributors"])
    media_title = utilities.generate_unique_title()
    media_description = f"Automation test description{utilities.generate_random_number(1, 1000)}"

    with allure.step("Creating a private knowledge base"):
        knowledge_base_factory.create(
            [utilities.kb_article_test_data["restricted_knowledge_bases"][0]["group"]])

    with allure.step("Signing in with a contributor account which doesn't belong to a private "
                     "knowledge base and navigating to the image gallery"):
        utilities.start_existing_session(cookies=test_user)
        utilities.navigate_to_link(utilities.different_endpoints["media_gallery"])

    with check, allure.step("Clicking on the 'Upload' button and verifying that the 'Who can "
                            "see this image' picker is not displayed"):
        sumo_pages.media_gallery.click_on_upload_a_new_media_file_button()
        expect(sumo_pages.media_gallery.upload_modal_knowledge_base_picker).to_have_count(0)

    with allure.step("Uploading an image and verifying that the image preview page is "
                     "displayed"):
        sumo_pages.add_kb_media_flow.add_new_media_file_to_gallery(
            title=media_title, description=media_description, open_upload_modal=False)
        expect(sumo_pages.media_gallery.image_heading).to_have_text(media_title)
        image_url = utilities.get_page_url()

    with check, allure.step("Searching for the image in the public image gallery and verifying "
                            "that it is listed"):
        utilities.navigate_to_link(utilities.different_endpoints["media_gallery"])
        sumo_pages.media_gallery.fill_search_media_gallery_searchbox_input_field(media_title)
        sumo_pages.media_gallery.click_on_media_gallery_searchbox_search_button()
        expect(sumo_pages.media_gallery.media_file(media_title)).to_be_visible()

    with check, allure.step("Signing out and verifying that the image page is available to "
                            "everyone"):
        utilities.delete_cookies()
        response = utilities.navigate_to_link(image_url)
        assert response is not None and response.status == 200
        expect(sumo_pages.media_gallery.image_heading).to_have_text(media_title)


# C4569782
@pytest.mark.mediaGalleryTests
def test_upload_knowledge_base_picker_lists_only_the_contributors_private_knowledge_base(
        page: Page, create_user_factory, create_group_factory, knowledge_base_factory):
    utilities = Utilities(page)
    sumo_pages = SumoPages(page)

    with allure.step("Creating two new groups and a private knowledge base for each of them"):
        member_group = create_group_factory.create()
        other_group = create_group_factory.create()
        member_knowledge_base = knowledge_base_factory.create([member_group])
        knowledge_base_factory.create([other_group])

    test_user = create_user_factory(groups=["forum-contributors", member_group])

    with allure.step("Signing in with a contributor account belonging to one of the groups and "
                     "navigating to the image gallery"):
        utilities.start_existing_session(cookies=test_user)
        utilities.navigate_to_link(utilities.different_endpoints["media_gallery"])

    with allure.step("Clicking on the 'Upload' button and on the 'Who can see this image' "
                     "picker"):
        sumo_pages.media_gallery.click_on_upload_a_new_media_file_button()
        sumo_pages.media_gallery.click_on_upload_modal_knowledge_base_picker()

    with check, allure.step("Verifying that the public option is listed inside the picker"):
        assert (MediaGalleryMessages.PUBLIC_KNOWLEDGE_BASE_OPTION in
                sumo_pages.media_gallery.get_upload_modal_public_knowledge_base_options())

    with check, allure.step("Verifying that only the private knowledge base of the contributor's "
                            "group is listed inside the picker"):
        listed = sumo_pages.media_gallery.get_upload_modal_private_knowledge_base_options()
        assert listed == [member_knowledge_base], (
            f"Expected only '{member_knowledge_base}' inside the picker, found: {listed}")


# C4570836
@pytest.mark.mediaGalleryTests
def test_upload_knowledge_base_picker_is_required(page: Page, create_user_factory):
    utilities = Utilities(page)
    sumo_pages = SumoPages(page)
    staff_user = create_user_factory(groups=["Staff"])

    with allure.step("Signing in with a staff account and navigating to the image gallery"):
        utilities.start_existing_session(cookies=staff_user)
        utilities.navigate_to_link(utilities.different_endpoints["media_gallery"])

    with allure.step("Clicking on the 'Upload' button and selecting an image via the 'Browse' "
                     "option without choosing who can see the image"):
        sumo_pages.media_gallery.click_on_upload_a_new_media_file_button()
        utilities.upload_file(sumo_pages.media_gallery.upload_modal_browse_button,
                              file_buffer=utilities.generate_in_memory_image())

    with check, allure.step("Verifying that the 'Please choose who can see the image' message is "
                            "displayed"):
        expect(sumo_pages.media_gallery.upload_modal_file_details).to_contain_text(
            MediaGalleryMessages.KNOWLEDGE_BASE_REQUIRED_MESSAGE)

    with check, allure.step("Verifying that the image was not uploaded"):
        expect(sumo_pages.media_gallery.upload_modal_image_preview).to_be_hidden()


# C4565365
@pytest.mark.mediaGalleryTests
@pytest.mark.parametrize("editor", ["staff", "contributor"])
@pytest.mark.parametrize("article_type", ["article", "template", "no_en_us_parent"])
def test_kb_restricted_visibility_insert_private_media(page: Page, editor, article_type,
                                                       create_user_factory,
                                                       create_group_factory,
                                                       knowledge_base_factory,
                                                       admin_context):
    sumo_pages = SumoPages(page)
    utilities = Utilities(page)
    article_options = {"is_template": article_type == "template"}
    if article_type == "no_en_us_parent":
        article_options.update(
            locale="ro", article_category="ro-translation-category",
            article_topic=utilities.kb_article_test_data["translated_parent_topic"])
    locale = article_options.get("locale", "en-US")

    with allure.step("Creating two private knowledge bases, each readable by a new group"):
        groups = [create_group_factory.create() for _ in range(2)]
        knowledge_bases = [knowledge_base_factory.create([group]) for group in groups]

    staff_user = create_user_factory(groups=["Staff", "Knowledge Base Reviewers",
                                             "forum-contributors"])
    contributor = create_user_factory(groups=["forum-contributors", *groups])
    editor_user = staff_user if editor == "staff" else contributor

    with allure.step("Signing in with a staff account and attaching an image to each private "
                     "knowledge base"):
        utilities.start_existing_session(cookies=staff_user)
        image_titles = []
        for knowledge_base in knowledge_bases:
            title = utilities.generate_unique_title()
            sumo_pages.top_navbar.click_on_media_gallery_option()
            sumo_pages.add_kb_media_flow.add_new_media_file_to_gallery(
                title=title, description=f"Automation test description {title}",
                locale=locale, knowledge_base=knowledge_base)
            expect(sumo_pages.media_gallery.image_heading).to_have_text(title)
            knowledge_base_factory.track_image(utilities.get_page_url())
            image_titles.append(title)
        image_title = image_titles[0]

    with allure.step("Creating an article restricted to the first private knowledge base and "
                     "approving its first revision"):
        article_details = sumo_pages.submit_kb_article_flow.submit_simple_kb_article(
            approve_first_revision=True, knowledge_bases=[knowledge_bases[0]], **article_options)

    with allure.step("Signing in with the editing account, clicking on 'Edit Article' and on "
                     "the 'Insert image...' option"):
        utilities.start_existing_session(cookies=editor_user)
        utilities.navigate_to_link(article_details["article_url"])
        sumo_pages.kb_article_page.click_on_edit_article_option()
        if sumo_pages.kb_edit_article_page.is_edit_anyway_option_visible():
            sumo_pages.kb_edit_article_page.click_on_edit_anyway_option()
        sumo_pages.kb_edit_article_page.click_on_insert_media_button()

    with check, allure.step("Verifying that the knowledge base filter lists only the public "
                            "and the article's private knowledge base"):
        expect(sumo_pages.media_gallery.insert_media_public_knowledge_base_option
               ).to_have_count(1)
        listed = sumo_pages.media_gallery.get_insert_media_private_knowledge_base_options()
        assert listed == [knowledge_bases[0]], (
            f"Expected only '{knowledge_bases[0]}' inside the filter, found: {listed}")

    with allure.step("Filtering by the private knowledge base and inserting its image"):
        sumo_pages.add_kb_media_flow.add_media_to_kb_article(
            file_type="Image", file_name=image_title, knowledge_base=knowledge_bases[0])

    with check, allure.step("Clicking on 'Preview Content' and verifying that the image is "
                            "displayed"):
        sumo_pages.kb_edit_article_page.click_on_preview_content_button()
        expect(sumo_pages.kb_edit_article_page.edit_article_preview_image(image_title)
               ).to_be_visible()
        assert sumo_pages.kb_edit_article_page.is_preview_image_loaded(image_title)

    with allure.step("Submitting the edit for review"):
        sumo_pages.kb_edit_article_page.click_submit_for_review_button()
        sumo_pages.kb_edit_article_page.fill_edit_article_changes_panel_comment(
            utilities.kb_article_test_data["changes_description"])
        sumo_pages.kb_edit_article_page.click_edit_article_changes_panel_submit_button()
        revision_id = sumo_pages.kb_article_show_history_page.get_last_revision_id()

    with allure.step("Approving the revision with the staff account"):
        utilities.start_existing_session(cookies=staff_user)
        sumo_pages.submit_kb_article_flow.approve_kb_revision(revision_id)

    with check, allure.step("Navigating to the article with the editing account and verifying "
                            "that the image is displayed"):
        utilities.start_existing_session(cookies=editor_user)
        utilities.navigate_to_link(article_details["article_url"])
        expect(sumo_pages.kb_article_page.kb_article_content_image(image_title)).to_be_visible()
        assert sumo_pages.kb_article_page.is_content_image_loaded(image_title)

    with allure.step("Deleting the article with the admin account, so that its knowledge "
                     "bases can be deleted"):
        admin_context.utilities().navigate_to_link(article_details["article_show_history_url"])
        admin_context.sumo_pages().kb_article_deletion_flow.delete_kb_article()


# C4565366
@pytest.mark.mediaGalleryTests
@pytest.mark.parametrize("editor", ["staff", "contributor"])
def test_kb_restricted_visibility_insert_public_media(page: Page, editor, create_user_factory,
                                                      create_group_factory,
                                                      knowledge_base_factory,
                                                      admin_context):
    sumo_pages = SumoPages(page)
    utilities = Utilities(page)
    image_title = utilities.generate_unique_title()

    with allure.step("Creating a private knowledge base readable by a new group"):
        group = create_group_factory.create()
        knowledge_base = knowledge_base_factory.create([group])

    staff_user = create_user_factory(groups=["Staff", "Knowledge Base Reviewers",
                                             "forum-contributors"])
    contributor = create_user_factory(groups=["forum-contributors", group])
    editor_user = staff_user if editor == "staff" else contributor

    with allure.step("Signing in with a staff account and uploading a public image"):
        utilities.start_existing_session(cookies=staff_user)
        sumo_pages.top_navbar.click_on_media_gallery_option()
        sumo_pages.add_kb_media_flow.add_new_media_file_to_gallery(
            title=image_title, description=f"Automation test description {image_title}",
            knowledge_base=MediaGalleryMessages.PUBLIC_KNOWLEDGE_BASE_OPTION)
        expect(sumo_pages.media_gallery.image_heading).to_have_text(image_title)
        knowledge_base_factory.track_image(utilities.get_page_url())

    with allure.step("Creating an article restricted to the private knowledge base and "
                     "approving its first revision"):
        article_details = sumo_pages.submit_kb_article_flow.submit_simple_kb_article(
            approve_first_revision=True, knowledge_bases=[knowledge_base])

    with allure.step("Signing in with the editing account, clicking on 'Edit Article' and on "
                     "the 'Insert image...' option"):
        utilities.start_existing_session(cookies=editor_user)
        utilities.navigate_to_link(article_details["article_url"])
        sumo_pages.kb_article_page.click_on_edit_article_option()
        if sumo_pages.kb_edit_article_page.is_edit_anyway_option_visible():
            sumo_pages.kb_edit_article_page.click_on_edit_anyway_option()
        sumo_pages.kb_edit_article_page.click_on_insert_media_button()

    with check, allure.step("Verifying that the knowledge base filter defaults to the public "
                            "option"):
        expect(sumo_pages.media_gallery.insert_media_knowledge_base_filter).to_have_value("")

    with allure.step("Inserting the public image"):
        sumo_pages.add_kb_media_flow.add_media_to_kb_article(
            file_type="Image", file_name=image_title)

    with check, allure.step("Clicking on 'Preview Content' and verifying that the image is "
                            "displayed"):
        sumo_pages.kb_edit_article_page.click_on_preview_content_button()
        expect(sumo_pages.kb_edit_article_page.edit_article_preview_image(image_title)
               ).to_be_visible()
        assert sumo_pages.kb_edit_article_page.is_preview_image_loaded(image_title)

    with allure.step("Submitting the edit for review"):
        sumo_pages.kb_edit_article_page.click_submit_for_review_button()
        sumo_pages.kb_edit_article_page.fill_edit_article_changes_panel_comment(
            utilities.kb_article_test_data["changes_description"])
        sumo_pages.kb_edit_article_page.click_edit_article_changes_panel_submit_button()
        revision_id = sumo_pages.kb_article_show_history_page.get_last_revision_id()

    with allure.step("Approving the revision with the staff account"):
        utilities.start_existing_session(cookies=staff_user)
        sumo_pages.submit_kb_article_flow.approve_kb_revision(revision_id)

    with check, allure.step("Navigating to the article with the editing account and verifying "
                            "that the image is displayed"):
        utilities.start_existing_session(cookies=editor_user)
        utilities.navigate_to_link(article_details["article_url"])
        expect(sumo_pages.kb_article_page.kb_article_content_image(image_title)).to_be_visible()
        assert sumo_pages.kb_article_page.is_content_image_loaded(image_title)

    with allure.step("Deleting the article with the admin account, so that its knowledge "
                     "base can be deleted"):
        admin_context.utilities().navigate_to_link(article_details["article_show_history_url"])
        admin_context.sumo_pages().kb_article_deletion_flow.delete_kb_article()


# C4572280
@pytest.mark.mediaGalleryTests
@pytest.mark.parametrize("include_public_knowledge_bases", [False, True])
def test_kb_multiple_knowledge_bases_insert_only_public_media(
        page: Page, include_public_knowledge_bases, create_user_factory, create_group_factory,
        knowledge_base_factory, admin_context):
    sumo_pages = SumoPages(page)
    utilities = Utilities(page)
    search_token = utilities.generate_unique_title()

    with allure.step("Creating two private knowledge bases, each readable by a new group"):
        groups = [create_group_factory.create() for _ in range(2)]
        private_knowledge_bases = [knowledge_base_factory.create([group]) for group in groups]

    with allure.step("Creating two public knowledge bases"):
        public_knowledge_bases = ([knowledge_base_factory.create(is_public=True)
                                   for _ in range(2)]
                                  if include_public_knowledge_bases else [])

    staff_user = create_user_factory(groups=["Staff", "Knowledge Base Reviewers",
                                             "forum-contributors"])
    contributor = create_user_factory(groups=["forum-contributors", *groups])

    with allure.step("Signing in with a staff account and uploading a public image and an "
                     "image to each private knowledge base"):
        utilities.start_existing_session(cookies=staff_user)
        image_titles = {}
        for knowledge_base in [MediaGalleryMessages.PUBLIC_KNOWLEDGE_BASE_OPTION,
                               *private_knowledge_bases]:
            title = utilities.generate_unique_title()
            sumo_pages.top_navbar.click_on_media_gallery_option()
            sumo_pages.add_kb_media_flow.add_new_media_file_to_gallery(
                title=title, description=f"Automation test description {search_token}",
                knowledge_base=knowledge_base)
            expect(sumo_pages.media_gallery.image_heading).to_have_text(title)
            knowledge_base_factory.track_image(utilities.get_page_url())
            image_titles[knowledge_base] = title
        public_image_title = image_titles.pop(MediaGalleryMessages.PUBLIC_KNOWLEDGE_BASE_OPTION)
        private_image_titles = list(image_titles.values())

    with allure.step("Creating an article assigned to all the created knowledge bases and "
                     "approving its first revision"):
        article_details = sumo_pages.submit_kb_article_flow.submit_simple_kb_article(
            approve_first_revision=True,
            knowledge_bases=[*private_knowledge_bases, *public_knowledge_bases])

    with allure.step("Signing in with a contributor account belonging to both groups, clicking "
                     "on 'Edit Article' and on the 'Insert image...' option"):
        utilities.start_existing_session(cookies=contributor)
        utilities.navigate_to_link(article_details["article_url"])
        sumo_pages.kb_article_page.click_on_edit_article_option()
        if sumo_pages.kb_edit_article_page.is_edit_anyway_option_visible():
            sumo_pages.kb_edit_article_page.click_on_edit_anyway_option()
        sumo_pages.kb_edit_article_page.click_on_insert_media_button()

    with allure.step("Searching for the uploaded images and selecting the public one"):
        sumo_pages.media_gallery.fill_search_modal_gallery_searchbox_input_field(search_token)
        sumo_pages.media_gallery.select_media_file_from_list(public_image_title, is_modal=True)

    with check, allure.step("Verifying that the knowledge base filter is not displayed"):
        expect(sumo_pages.media_gallery.insert_media_knowledge_base_filter).to_have_count(0)

    with check, allure.step("Verifying that the private images are not listed"):
        for title in private_image_titles:
            expect(sumo_pages.media_gallery.media_file(title)).to_have_count(0)

    with allure.step("Inserting the public image"):
        sumo_pages.media_gallery.click_on_insert_media_button()

    with check, allure.step("Clicking on 'Preview Content' and verifying that the image is "
                            "displayed"):
        sumo_pages.kb_edit_article_page.click_on_preview_content_button()
        expect(sumo_pages.kb_edit_article_page.edit_article_preview_image(public_image_title)
               ).to_be_visible()
        assert sumo_pages.kb_edit_article_page.is_preview_image_loaded(public_image_title)

    with allure.step("Submitting the edit for review"):
        sumo_pages.kb_edit_article_page.click_submit_for_review_button()
        sumo_pages.kb_edit_article_page.fill_edit_article_changes_panel_comment(
            utilities.kb_article_test_data["changes_description"])
        sumo_pages.kb_edit_article_page.click_edit_article_changes_panel_submit_button()
        revision_id = sumo_pages.kb_article_show_history_page.get_last_revision_id()

    with allure.step("Approving the revision with the staff account"):
        utilities.start_existing_session(cookies=staff_user)
        sumo_pages.submit_kb_article_flow.approve_kb_revision(revision_id)

    with check, allure.step("Navigating to the article with the contributor account and "
                            "verifying that the image is displayed"):
        utilities.start_existing_session(cookies=contributor)
        utilities.navigate_to_link(article_details["article_url"])
        expect(sumo_pages.kb_article_page.kb_article_content_image(public_image_title)
               ).to_be_visible()
        assert sumo_pages.kb_article_page.is_content_image_loaded(public_image_title)

    with allure.step("Deleting the article with the admin account, so that its knowledge "
                     "bases can be deleted"):
        admin_context.utilities().navigate_to_link(article_details["article_show_history_url"])
        admin_context.sumo_pages().kb_article_deletion_flow.delete_kb_article()


# C4565402
@pytest.mark.mediaGalleryTests
def test_private_images_follow_their_knowledge_base_visibility(page: Page, create_group_factory,
                                                               knowledge_base_factory,
                                                               admin_context):
    sumo_pages = SumoPages(page)
    utilities = Utilities(page)
    admin_session = utilities.username_extraction_from_email(utilities.staff_user)
    image_title = utilities.generate_unique_title()

    with allure.step("Creating a private knowledge base readable by a new group"):
        group = create_group_factory.create()
        knowledge_base = knowledge_base_factory.create([group])

    with allure.step("Signing in with an admin account and attaching an image to the private "
                     "knowledge base"):
        utilities.start_existing_session(session_file_name=admin_session)
        sumo_pages.top_navbar.click_on_media_gallery_option()
        sumo_pages.add_kb_media_flow.add_new_media_file_to_gallery(
            title=image_title, description=f"Automation test description {image_title}",
            knowledge_base=knowledge_base)
        expect(sumo_pages.media_gallery.image_heading).to_have_text(image_title)
        image_url = utilities.get_page_url()
        knowledge_base_factory.track_image(image_url)
        image_file_src = sumo_pages.media_gallery.get_image_file_src()
        image_file_url = sumo_pages.media_gallery.get_image_file_url()

    with check, allure.step("Verifying that the image file is stored in the private bucket"):
        expect(sumo_pages.media_gallery.image_file).to_have_attribute(
            "src", re.compile(r"^/private-media/private/"))

    with allure.step("Signing out"):
        utilities.delete_cookies()

    with check, allure.step("Verifying as a signed-out user that the image page returns 404"):
        response = utilities.navigate_to_link(image_url)
        assert response is not None and response.status == 404

    with check, allure.step("Verifying as a signed-out user that the image file returns 404"):
        response = utilities.navigate_to_link(image_file_url)
        assert response is not None and response.status == 404

    with check, allure.step("Verifying that the image is not listed by the public gallery "
                            "search"):
        utilities.navigate_to_link(utilities.different_endpoints["media_gallery"])
        sumo_pages.media_gallery.fill_search_media_gallery_searchbox_input_field(image_title)
        sumo_pages.media_gallery.click_on_media_gallery_searchbox_search_button()
        expect(sumo_pages.media_gallery.media_file(image_title)).to_have_count(0)

    with allure.step("Making the knowledge base public with the admin account"):
        admin_context.sumo_pages().admin_knowledge_bases_flows.change_knowledge_base_visibility(
            knowledge_base, is_public=True)

    with check, allure.step("Verifying as a signed-out user that the image page returns 200"):
        response = utilities.navigate_to_link(image_url)
        assert response is not None and response.status == 200

    with check, allure.step("Verifying as a signed-out user that the image file returns 200"):
        response = utilities.navigate_to_link(image_file_url)
        assert response is not None and response.status == 200

    with check, allure.step("Verifying that the image is listed by the public gallery search"):
        utilities.navigate_to_link(utilities.different_endpoints["media_gallery"])
        sumo_pages.media_gallery.fill_search_media_gallery_searchbox_input_field(image_title)
        sumo_pages.media_gallery.click_on_media_gallery_searchbox_search_button()
        expect(sumo_pages.media_gallery.media_file(image_title)).to_have_count(1)

    with check, allure.step("Signing in with the admin account and verifying that the image file "
                            "was not moved"):
        utilities.start_existing_session(session_file_name=admin_session)
        utilities.navigate_to_link(image_url)
        expect(sumo_pages.media_gallery.image_file).to_have_attribute("src", image_file_src)

    with allure.step("Making the knowledge base private again with the admin account"):
        admin_context.sumo_pages().admin_knowledge_bases_flows.change_knowledge_base_visibility(
            knowledge_base, is_public=False, group_names=[group])

    with allure.step("Signing out"):
        utilities.delete_cookies()

    with check, allure.step("Verifying as a signed-out user that the image page returns 404"):
        response = utilities.navigate_to_link(image_url)
        assert response is not None and response.status == 404

    with check, allure.step("Verifying as a signed-out user that the image file returns 404"):
        response = utilities.navigate_to_link(image_file_url)
        assert response is not None and response.status == 404

    with check, allure.step("Verifying that the image is no longer listed by the public "
                            "gallery search"):
        utilities.navigate_to_link(utilities.different_endpoints["media_gallery"])
        sumo_pages.media_gallery.fill_search_media_gallery_searchbox_input_field(image_title)
        sumo_pages.media_gallery.click_on_media_gallery_searchbox_search_button()
        expect(sumo_pages.media_gallery.media_file(image_title)).to_have_count(0)

    with check, allure.step("Signing in with the admin account and verifying that the image file "
                            "was not moved"):
        utilities.start_existing_session(session_file_name=admin_session)
        utilities.navigate_to_link(image_url)
        expect(sumo_pages.media_gallery.image_file).to_have_attribute("src", image_file_src)


# C4565403
@pytest.mark.mediaGalleryTests
def test_knowledge_bases_made_public_are_not_listed_in_the_media_modals(
        page: Page, create_user_factory, create_group_factory, knowledge_base_factory,
        admin_context):
    sumo_pages = SumoPages(page)
    utilities = Utilities(page)
    staff_user = create_user_factory(groups=["Staff", "Knowledge Base Reviewers",
                                             "forum-contributors"])

    with allure.step("Creating a private knowledge base readable by a new group"):
        knowledge_base = knowledge_base_factory.create([create_group_factory.create()])

    with allure.step("Signing in with a staff account, navigating to the image gallery and "
                     "clicking on the 'Upload' button"):
        utilities.start_existing_session(cookies=staff_user)
        sumo_pages.top_navbar.click_on_media_gallery_option()
        sumo_pages.media_gallery.click_on_upload_a_new_media_file_button()

    with check, allure.step("Verifying that the private knowledge base is listed inside the "
                            "'Who can see this image' picker"):
        expect(sumo_pages.media_gallery.upload_modal_knowledge_base_option(knowledge_base)
               ).to_have_count(1)

    with allure.step("Opening a new article and clicking on the 'Insert image...' option"):
        utilities.navigate_to_link(f"{HomepageMessages.STAGE_HOMEPAGE_URL}/en-US/kb/new")
        sumo_pages.kb_submit_kb_article_form_page.click_on_insert_media_button()

    with check, allure.step("Verifying that the private knowledge base is listed inside the "
                            "knowledge base filter"):
        expect(sumo_pages.media_gallery.insert_media_knowledge_base_option(knowledge_base)
               ).to_have_count(1)

    with allure.step("Making the knowledge base public with an admin account"):
        admin_context.sumo_pages().admin_knowledge_bases_flows.change_knowledge_base_visibility(
            knowledge_base, is_public=True)

    with allure.step("Closing the 'Insert image...' modal, navigating to the image gallery and "
                     "clicking on the 'Upload' button"):
        sumo_pages.media_gallery.click_on_cancel_media_insert()
        sumo_pages.top_navbar.click_on_media_gallery_option()
        sumo_pages.media_gallery.click_on_upload_a_new_media_file_button()

    with check, allure.step("Verifying that the knowledge base is no longer listed inside the "
                            "'Who can see this image' picker"):
        expect(sumo_pages.media_gallery.upload_modal_knowledge_base_picker).to_be_visible()
        expect(sumo_pages.media_gallery.upload_modal_knowledge_base_option(knowledge_base)
               ).to_have_count(0)

    with allure.step("Opening a new article and clicking on the 'Insert image...' option"):
        utilities.navigate_to_link(f"{HomepageMessages.STAGE_HOMEPAGE_URL}/en-US/kb/new")
        sumo_pages.kb_submit_kb_article_form_page.click_on_insert_media_button()

    with check, allure.step("Verifying that the knowledge base is no longer listed inside the "
                            "knowledge base filter"):
        expect(sumo_pages.media_gallery.insert_media_panel).to_be_visible()
        expect(sumo_pages.media_gallery.insert_media_knowledge_base_option(knowledge_base)
               ).to_have_count(0)
