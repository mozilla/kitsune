from urllib.parse import urljoin

from playwright.sync_api import Page

from playwright_tests.core.basepage import BasePage


class MediaGallery(BasePage):
    def __init__(self, page: Page):
        super().__init__(page)

        """General page locators belonging to the Image Gallery page."""
        self.upload_a_new_media_file_button = page.locator("a#btn-upload")
        self.search_gallery_searchbox = page.locator("form#gallery-search input[name='q']")
        self.search_gallery_search_button = page.locator(
            "form#gallery-search button.search-button")
        self.media_file = lambda media_file_name: page.locator(
            f"ol#media-list li a[title='{media_file_name}']")

        """Locators belonging to the Upload media modal."""
        self.upload_modal_image_preview = page.locator("//img[@class='preview']")
        self.upload_modal_delete_image = page.locator("//input[@value='Delete this image']")
        self.upload_modal_browse_button = page.locator("//input[@id='id_file']")
        self.upload_modal_locale_dropdown = page.locator("//select[@id='id_locale']")
        self.upload_modal_title_input_field = page.locator("//input[@id='id_title']")
        self.upload_modal_description_field = page.locator("//textarea[@id='id_description']")
        self.upload_modal_cancel_button = page.locator("//input[@value='Cancel']")
        self.upload_modal_upload_button = page.locator("//input[@value='Upload']")
        self.cancel_image_upload_during_upload_progress_button = page.locator(
            "//div[@class='field progress file off']//a[text()='Cancel']")
        self.upload_modal_file_details = page.locator("div.upload-media.file div.details")
        self.upload_modal_knowledge_base_picker = page.locator(
            "form#gallery-upload-image select[name='knowledge_base']")
        self.upload_modal_public_knowledge_base_options = page.locator(
            "form#gallery-upload-image select[name='knowledge_base'] > option")
        self.upload_modal_private_knowledge_base_options = page.locator(
            "form#gallery-upload-image select[name='knowledge_base'] optgroup option")
        self.upload_modal_knowledge_base_option = lambda name: (
            self.upload_modal_knowledge_base_picker.locator("option", has_text=name))

        """Locators belonging to the Edit Media description page."""
        self.edit_image_description_textarea = page.locator("//textarea[@id='id_description']")
        self.edit_image_save_image_button = page.locator("//button[text()='Save image']")

        """Locators belonging to the media item preview page."""
        self.image_heading = page.locator("h1[class='sumo-page-heading']")
        self.image_file = page.locator("div#media-view img")
        self.image_creator = page.locator("ul#media-meta li[class='creator'] a")
        self.image_description = page.locator("div[class='description'] p")
        self.articles_subtext = page.locator("div[class='documents'] p")
        self.image_in_documents_list = page.locator("div[class='documents'] li a")
        self.delete_this_image_button = page.locator("form#media-actions button")
        self.edit_this_image_button = page.locator("form#media-actions a")

        """Locators belonging to the insert media functionality at KB article level."""
        self.insert_media_panel = page.locator("div#media-modal")
        self.insert_media_panel_loading = page.locator("div#media-modal section.processing")
        self.selected_modal_media_file = lambda media_file_name: page.locator(
            f"div#media-modal ol#media-list li.selected a[title='{media_file_name}']")
        self.search_gallery_searchbox_modal = page.locator("form#gallery-modal-search input")
        self.search_gallery_search_button_modal = page.locator("form#gallery-modal-search button")
        self.cancel_media_insert_button = page.locator("a[href='#cancel']")
        self.upload_media_button = page.locator("//form[@id='gallery-upload-image']//"
                                                "input[@name='upload']")
        self.insert_media_button = page.locator("div#media-modal div.submit button")
        self.insert_media_knowledge_base_filter = page.locator(
            "div#media-modal div.kb-filter select")
        self.insert_media_public_knowledge_base_option = page.locator(
            "div#media-modal div.kb-filter select option[value='']")
        self.insert_media_private_knowledge_base_options = page.locator(
            "div#media-modal div.kb-filter select option:not([value=''])")
        self.insert_media_knowledge_base_option = lambda name: (
            self.insert_media_knowledge_base_filter.locator("option", has_text=name))
        self.linked_in_document = lambda document_name: page.locator(
            "div[class='documents'] li").get_by_role("link", name=document_name, exact=True)

        """Locators belonging to the delete image confirmation page."""
        self.delete_image_confirmation_button = page.locator(
            "form[method='post'] button[type='submit']")

        """Locators belonging to the Image Gallery pagination.
        Note: the rendered markup is <ol class="pagination cf">, so the 'pagination' class is
        targeted via the CSS class selector (which matches multi-class elements) rather than an
        exact @class match.
        """
        self.media_list_files = page.locator("ol#media-list li a")
        self.pagination_section = page.locator("ol.pagination")
        self.pagination_page = lambda page_number: page.locator(
            "ol.pagination li").get_by_role("link", name=str(page_number), exact=True)
        self.selected_pagination_page = page.locator("ol.pagination li.selected a")
        self.next_pagination_button = page.locator("ol.pagination a.btn-page-next")
        self.previous_pagination_button = page.locator("ol.pagination a.btn-page-prev")


    """General actions against the Image Gallery page."""
    def click_on_upload_a_new_media_file_button(self):
        """Click on the 'Upload' button inside the Image Gallery page."""
        self._click(self.upload_a_new_media_file_button)

    def click_on_a_media_file_from_gallery(self, media_file_name: str):
        """
        Click on a media file displayed inside the Image Gallery page.
        Args:
            media_file_name (str): The name of the media file.
        """
        self._click(self.media_file(media_file_name))

    """Actions against the 'Upload' media modal."""
    def click_on_upload_modal_delete_this_image_button(self):
        """Clicking on the 'Delete this Image' button from the 'Upload' media modal."""
        self._click(self.upload_modal_delete_image)

    def select_upload_modal_locale(self, locale: str):
        """
        Selects a locale (based on value) from the 'Locale' dropdown inside the 'Upload' modal.
        Args:
            locale (str): Locale value.
        """
        self._select_option_by_value(self.upload_modal_locale_dropdown, locale)

    def fill_upload_modal_title_field(self, title: str):
        """
        Fill data inside the 'Title' field from the 'Upload' modal.
        Args:
            title (str): The title to be given to the newly uploaded media file.
        """
        self._fill(self.upload_modal_title_input_field, title)

    def fill_upload_modal_description_field(self, description: str):
        """
        Fill data inside the 'Description' field from the 'Upload' modal.
        Args:
            description (str): The description to be given to the newly uploaded media file.
        """
        self._fill(self.upload_modal_description_field, description)

    def click_on_upload_modal_knowledge_base_picker(self):
        """Click on the 'Who can see this image' picker from the 'Upload' modal."""
        self._click(self.upload_modal_knowledge_base_picker)

    def select_upload_modal_knowledge_base(self, knowledge_base: str):
        """Select who can see the image from the 'Upload' modal picker, by label."""
        self._select_option_by_label(self.upload_modal_knowledge_base_picker, knowledge_base)

    def get_upload_modal_public_knowledge_base_options(self) -> list[str]:
        """The options listed above the private knowledge bases group of the picker."""
        return [option.strip() for option in self._get_text_content_of_all_locators(
            self.upload_modal_public_knowledge_base_options)]

    def get_upload_modal_private_knowledge_base_options(self) -> list[str]:
        """The private knowledge bases listed inside the picker."""
        return [option.strip() for option in self._get_text_content_of_all_locators(
            self.upload_modal_private_knowledge_base_options)]

    def click_on_upload_modal_cancel_button(self):
        """Click on the 'Cancel' button from the 'Upload' modal."""
        self._click(self.upload_modal_cancel_button)

    def click_on_upload_modal_upload_button(self):
        """Click on the 'Upload' button from the 'Upload' modal."""
        self._click(self.upload_modal_upload_button)

    def click_on_cancel_button_during_upload_progress(self):
        """
        Click on the 'Cancel' button which is displayed during the image upload progress inside
        the 'Upload' modal. (Note that this button is displayed briefly until the image preview was
        successfully rendered)
        """
        self._click(self.cancel_image_upload_during_upload_progress_button)

    def wait_for_image_preview(self):
        """Wait for the uploaded image to be rendered inside the 'Upload' modal preview section.

        This must complete before submitting the upload, otherwise the image is submitted before
        it finished rendering. The wait raises if the preview never appears instead of silently
        continuing.
        """
        self._wait_for_locator(
            self.upload_modal_image_preview, timeout=10000, raise_exception=True)

    """Actions against the media preview page."""
    def click_on_image_creator_link(self):
        """Click on the image creator link inside the image preview page."""
        self._click(self.image_creator)

    def click_on_a_linked_in_document(self, document_name: str):
        """
        Click on a document listed under the 'Articles' section from the image preview page.
        Args:
             document_name (str): Document name.
        """
        self._click(self.linked_in_document(document_name))

    def get_image_file_src(self) -> str:
        """The 'src' of the image file shown on the media item preview page, as rendered."""
        return self._get_element_attribute_value(self.image_file, "src")

    def get_image_file_url(self) -> str:
        """The absolute address of the image file shown on the media item preview page."""
        return urljoin(self.page.url, self.get_image_file_src())

    def click_on_delete_this_image_button(self):
        """Click on the 'Delete this Image' button from the image preview page."""
        self._click(self.delete_this_image_button)

    def click_on_edit_this_image_button(self):
        """Click on the 'Edit this Image' button from the image preview page."""
        self._click(self.edit_this_image_button)

    """Actions against the image description edit page."""
    def fill_into_image_description_edit_textarea(self, text: str):
        """
            Fill data inside the 'Description' textarea from the edit image description page.
            Args:
                text (str): The new image description to be added.
        """
        self._clear_field(self.edit_image_description_textarea)
        self._fill(self.edit_image_description_textarea, text)

    def click_on_image_description_edit_save_button(self):
        """Click on the 'Save image' button from the edit image description page."""
        self._click(self.edit_image_save_image_button, wait_for_navigation=True)

    """Actions against the Image Gallery's search functionality."""
    def fill_search_media_gallery_searchbox_input_field(self, text: str):
        """
            Fill data inside the Image Gallery's search box.
            Args:
                text (str): Search string.
        """
        self._fill(self.search_gallery_searchbox, text)

    def click_on_media_gallery_searchbox_search_button(self):
        """Click on the search button next to the Image Gallery's search box."""
        self._click(self.search_gallery_search_button)

    """Actions against the Image Gallery pagination."""
    def get_displayed_media_files_links(self) -> list[str]:
        """
        Return the list of media file links (href) displayed on the current pagination page.
        The link is used over the title since it is unique per media file.
        """
        self._wait_for_locator(self.media_list_files.first)
        return self._get_element_attribute_value(self.media_list_files.all(), "href")

    def click_on_a_pagination_page(self, page_number: int):
        """
        Click on a specific pagination page number.
        Args:
            page_number (int): The pagination page number to navigate to.
        """
        self._click(self.pagination_page(page_number))

    def click_on_the_next_pagination_page(self):
        """Click on the 'Next' pagination button."""
        self._click(self.next_pagination_button)

    def click_on_the_previous_pagination_page(self):
        """Click on the 'Previous' pagination button."""
        self._click(self.previous_pagination_button)

    """Actions against the 'Insert Image...' kb panel."""
    def fill_search_modal_gallery_searchbox_input_field(self, text: str):
        """
        Fill data inside search box available inside the 'Insert image...' panel.
        Args:
            text(): Search string.
        """
        self._fill(self.search_gallery_searchbox_modal, text)

    def click_on_search_modal_gallery_search_button(self):
        """
        Click on the search button next to the search box available inside the 'Insert image...'
        panel.
        """
        self._click(self.search_gallery_search_button_modal)

    def get_insert_media_private_knowledge_base_options(self) -> list[str]:
        """The private knowledge bases listed by the 'Insert image...' modal filter."""
        self._wait_for_locator(self.insert_media_knowledge_base_filter)
        return [option.strip() for option in self._get_text_content_of_all_locators(
            self.insert_media_private_knowledge_base_options)]

    def select_insert_media_knowledge_base(self, knowledge_base: str):
        """Filter the 'Insert image...' modal by a knowledge base, by label."""
        self._select_option_by_label(self.insert_media_knowledge_base_filter, knowledge_base)

    def click_on_cancel_media_insert(self):
        """Click on the 'Cancel' button from the 'Insert image...' modal."""
        self._click(self.cancel_media_insert_button)

    def click_on_insert_media_button(self):
        """Click on the 'Insert Image' button from the 'Insert image...' modal."""
        self._click(self.insert_media_button,
                    expected_locator_to_be_hidden=self.insert_media_panel)

    def click_on_upload_media_button(self):
        """Click on the 'Upload Image' button from the 'Insert image...' modal."""
        self._click(self.upload_media_button)

    def select_media_file_from_list(self, media_file_name: str, is_modal=False):
        """
        Select a media item from the 'Insert image...' modal.
        Args:
            media_file_name (str): The name of the media item to be selected.
            is_modal (bool): If (True) we are targeting the 'Insert image...'kb article panel. If
            (False) we are targeting the search box available inside the 'Image Gallery' page.
        """
        if is_modal:
            # The modal loads an unfiltered list on open and replaces it when the search
            # returns, dropping any selection made on the old list. Let the initial load
            # finish, then wait for the search results before selecting.
            self._wait_for_locator_to_be_hidden(
                self.insert_media_panel_loading, timeout=10000, raise_exception=True)
            self.click_on_search_modal_gallery_search_button()
            self._wait_for_locator_to_be_hidden(
                self.insert_media_panel_loading, timeout=10000, raise_exception=True)
            self._click(self.media_file(media_file_name),
                        expected_locator=self.selected_modal_media_file(media_file_name))
        else:
            self.click_on_media_gallery_searchbox_search_button()
            # We need to wait a bit so that the list finishes to update in case of search.
            self._wait_for_given_timeout(1000)
            self._click(self.media_file(media_file_name))


    """Actions against the media file deletion confirmation page."""
    def click_on_delete_this_image_confirmation_button(self):
        self._click(self.delete_image_confirmation_button)
