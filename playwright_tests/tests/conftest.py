import random
import string
from types import SimpleNamespace

import requests
import allure
import pytest
from playwright.sync_api import Page
from slugify import slugify
from playwright_tests.core.utilities import Utilities
from playwright_tests.messages.homepage_messages import HomepageMessages
from playwright._impl._errors import Error as PlaywrightError, TargetClosedError

from playwright_tests.pages.sumo_pages import SumoPages


@pytest.fixture(autouse=True)
def navigate_to_homepage(page: Page):
    """
    Sets the default navigation timeout, blocks Pontoon requests, and navigates to the SuMo
    homepage. 502/503 responses on the initial navigation are retried by `navigate_to_link`. A
    passive response listener records the status of the last main-frame navigation response on
    `page._last_main_nav_status`, so `BasePage._recover_if_on_error_page` can reload the page
    when a click navigates to a 502/503.
    """
    utilities = Utilities(page)
    page.set_default_navigation_timeout(30000)
    page.route("**/pontoon.mozilla.org/**", utilities.block_request)

    page._last_main_nav_status = None

    def _track_main_nav_status(response):
        try:
            if (response.request.is_navigation_request()
                    and response.frame == page.main_frame):
                page._last_main_nav_status = response.status
        except Exception as e:
            print(f"Nav-status listener ignored error: {e}")

    page.on("response", _track_main_nav_status)
    utilities.navigate_to_link(HomepageMessages.STAGE_HOMEPAGE_URL)
    return page

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call) -> None:
    """
    This pytest hook is triggered after each test execution.
    If a test failure occurred (including pytest assertion failures) we are saving & attaching the
    test execution screencast to the allure report for better debugging.
    """
    outcome = yield  # Capture the result of the test execution.

    # Ensure that the hook is executed during the test execution phase.
    if call.when == "call":
        report = outcome.get_result()  # Retrieve the test execution report.

        # Ensure the test has failed and involves Playwright automation.
        if report.failed and "page" in item.funcargs:
            page: Page = item.funcargs["page"]  # Retrieve the page object from the test args.

            # Gather the default page plus any extra windows opened during the
            # test. Each extra window lives in its own browser context (created
            # via Utilities.create_new_context_page) with its own video.
            pages = [page] + list(getattr(page, "_extra_pages", []))

            # Snapshot each window's video, then close its context so the video
            # file is flushed to disk before we read it. A context shared by
            # several pages is only closed once.
            windows = []
            closed_contexts = set()
            for index, current_page in enumerate(pages):
                try:
                    video = current_page.video
                except Exception as error:  # page may already be closed by the test
                    print(f"Could not access video for window {index + 1}: {error}")
                    video = None
                windows.append(video)
                try:
                    context = current_page.context
                    if id(context) not in closed_contexts:
                        closed_contexts.add(id(context))
                        context.close()  # Close to ensure the video is saved.
                except Exception as error:
                    print(f"Could not close context for window {index + 1}: {error}")

            # Attach each window's screencast to the Allure report. For
            # single-window tests the name is unchanged; multi-window tests get
            # a per-window suffix so all screencasts are distinguishable.
            multiple_windows = len([v for v in windows if v]) > 1
            for index, video in enumerate(windows):
                if not video:
                    continue
                try:
                    video_path = video.path()
                    suffix = f"-window-{index + 1}" if multiple_windows else ""
                    allure.attach(
                        open(video_path, 'rb').read(),
                        name=f"{slugify(item.nodeid)}{suffix}.webm",
                        attachment_type=allure.attachment_type.WEBM
                    )
                except Exception as error:
                    print(f"Could not attach screencast for window {index + 1}: {error}")


@pytest.fixture()
def browser_context_args(browser_context_args):
    """
    Modifying the default browser context to include the custom user agent.
    """
    return {
        "user_agent": Utilities.user_agent,
        "extra_http_headers":{
            f"{Utilities.fxa_browser_challenge_header}": f"{Utilities.fxa_browser_challenge_value}"
        },
        **browser_context_args,
    }


@pytest.fixture()
def create_user_factory(page: Page, request):
    created_users = []
    utilities = Utilities(page)
    session_id = utilities.get_session_id(utilities.username_extraction_from_email(
        utilities.staff_user))

    def _create_user(username: str = None, groups: [str] = None, permissions: [str] = None):
        """
        This helper function creates a test user account.

        Args:
            username (str): The username of the test user account.
            groups (list[str]): The groups to which the user belongs.
            permissions (list[str]): The permissions of the user.
        """
        endpoint = HomepageMessages.STAGE_HOMEPAGE_URL_EN_US + "users/api/create"
        generate_username = username is None
        # A request which timed out on our side may still have created the user, so a retry
        # then answers 409. A generated name is swapped for a fresh one in that case.
        for _ in range(3):
            if generate_username:
                username = ''.join(random.choice(
                    string.ascii_lowercase + string.digits) for _ in range(10))

            request_body = {
                "username": username,
                "groups": groups if groups else [],
                "permissions": permissions if permissions else [],
            }
            print(request_body)

            # Registered before the call, so a user created by a timed-out request is still
            # cleaned up. Deleting a user which was never created is a benign 404.
            created_users.append(username)
            data = utilities.post_test_api_request(
                endpoint, request_body, session_id,
                benign_statuses=(409,) if generate_username else ())
            if data.get("cookies"):
                break

        if not data.get("username") or not data.get("cookies"):
            raise AssertionError(
                f"The user creation API did not return a usable payload for '{username}': {data}"
            )

        print(f"User creation API responded with: {data}")
        return data

    def _cleanup():
        """
        Test finalizer function which triggers the deletion of the newly created test accounts.
        """
        endpoint = HomepageMessages.STAGE_HOMEPAGE_URL_EN_US + "users/api/trigger-delete"
        failed_deletions = []
        for username in created_users:
            print(f"Deleting created user: {username}")
            try:
                utilities.post_test_api_request(endpoint, {"username": username}, session_id,
                                                benign_statuses=(404,))
            except (requests.RequestException, AssertionError) as error:
                failed_deletions.append(f"{username} ({error})")

        if failed_deletions:
            print(f"WARNING: {len(failed_deletions)} test user(s) could not be deleted and are "
                  f"left on the environment: {', '.join(failed_deletions)}")


    request.addfinalizer(_cleanup)
    return _create_user

@pytest.fixture()
def restmail_test_account_creation(page: Page, request):
    """Factory for creating a restmail test account.

    Call with no args to get auto-generated credentials, or pass ``username``
    and/or ``password`` to override either one. Returns
    ``(username, password, cleanup)``. ``cleanup`` deletes the FxA account
    immediately and is also registered as a finalizer, so a test that doesn't
    need early teardown can ignore it. Calling ``cleanup()`` more than once is
    a no-op. The factory may be invoked multiple times in one test — each
    account is independently cleaned up.
    """
    sumo_pages = SumoPages(page)
    utilities = Utilities(page)

    def _create(username: str = None, password: str = None):
        if username is None:
            username = 'Test'.join(random.choice(
                string.ascii_lowercase + string.digits) for _ in range(3)) + "@restmail.net"
        if password is None:
            password = 'Test'.join(random.choice(
                string.ascii_lowercase + string.digits) for _ in range(3))

        user, user_password = sumo_pages.auth_flow_page.sign_in_flow(
            username=username, account_password=password, via_top_navbar=True,
            is_restmail=True, new_account=True
        )

        already_cleaned = False

        def cleanup():
            # Always delete in a fresh, cookieless context so the FxA
            # email/password form is shown — reusing the test's page hits the
            # "already-signed-in" path and pays the full locator timeout
            # before falling back.
            nonlocal already_cleaned
            if already_cleaned:
                return
            already_cleaned = True

            cleanup_page = utilities.create_new_context_page()
            try:
                cleanup_sumo_pages = SumoPages(cleanup_page)
                cleanup_sumo_pages.auth_flow_page.delete_test_account_flow(
                    user, user_password
                )
            except (TargetClosedError, Exception) as e:
                print(f"Restmail test account cleanup failed: {e}")
            finally:
                cleanup_page.context.close()

        request.addfinalizer(cleanup)
        return user, user_password, cleanup

    return _create


@pytest.fixture()
def admin_context(page: Page):
    """One isolated context signed in with the admin account, shared by a test's admin-side
    factories and steps. It is opened on first use and closed once every fixture depending on
    it has been torn down."""
    utilities = Utilities(page)
    staff_user = utilities.username_extraction_from_email(utilities.staff_user)
    state = SimpleNamespace(page=None, sumo_pages=None)

    def _sumo_pages() -> SumoPages:
        # Opened again when a test closed it.
        if state.page is None or state.page.is_closed():
            state.page = utilities.create_new_context_page()
            admin_utilities = Utilities(state.page)
            admin_utilities.navigate_to_homepage()
            admin_utilities.start_existing_session(session_file_name=staff_user)
            state.sumo_pages = SumoPages(state.page)
        return state.sumo_pages

    def _utilities() -> Utilities:
        _sumo_pages()
        return Utilities(state.page)

    yield SimpleNamespace(sumo_pages=_sumo_pages, utilities=_utilities)

    if state.page is not None and not state.page.is_closed():
        state.page.context.close()


@pytest.fixture()
def knowledge_base_factory(admin_context):
    """Create private or public knowledge bases through the knowledge bases admin page."""
    created_knowledge_bases = []
    created_images = []

    def _admin_flows():
        return admin_context.sumo_pages().admin_knowledge_bases_flows

    def _ensure(name: str, group_names: list[str] | None = None, is_public: bool = False) -> str:
        flows = _admin_flows()
        if not flows.is_knowledge_base_listed(name):
            flows.create_knowledge_base(name, group_names, is_public)
        return name

    def _create(group_names: list[str] | None = None, is_public: bool = False) -> str:
        name = "test-kb-" + "".join(
            random.choice(string.ascii_lowercase + string.digits) for _ in range(10))
        _admin_flows().create_knowledge_base(name, group_names, is_public)
        created_knowledge_bases.append(name)
        return name

    def _track_image(image_url: str):
        """Delete the image at teardown, since it keeps its knowledge base from being deleted."""
        created_images.append(image_url)

    yield SimpleNamespace(ensure=_ensure, create=_create, track_image=_track_image)

    for image_url in created_images:
        try:
            admin_context.utilities().navigate_to_link(image_url)
            admin_context.sumo_pages().add_kb_media_flow.delete_media_file()
        except (PlaywrightError, AssertionError) as error:
            print(f"WARNING: the '{image_url}' image could not be deleted: {error}")

    for name in created_knowledge_bases:
        try:
            _admin_flows().delete_knowledge_base(name, ignore_missing=True)
        except (PlaywrightError, AssertionError) as error:
            # An article which wasn't deleted still uses it, so the deletion is refused.
            print(f"WARNING: the '{name}' knowledge base could not be deleted: {error}")


@pytest.fixture()
def restricted_knowledge_bases(create_group_factory,
                               knowledge_base_factory) -> list[SimpleNamespace]:
    """Two new private knowledge bases, each readable by its own new group, so no test depends
    on shared knowledge bases whose visibility may have been changed."""
    knowledge_bases = []
    for _ in range(2):
        group = create_group_factory.create()
        knowledge_bases.append(
            SimpleNamespace(name=knowledge_base_factory.create([group]), group=group))
    return knowledge_bases


@pytest.fixture
def create_group_factory(admin_context):
    """Create user groups through the groups admin page."""
    created_groups = []

    def _create_group(group_name: str | None = None) -> str:
        if group_name is None:
            group_name = "test-group-" + ''.join(
                random.choice(string.ascii_lowercase + string.digits) for _ in range(10))
        admin_context.sumo_pages().admin_groups_flows.create_group(group_name)
        created_groups.append(group_name)
        return group_name

    def _delete_group(group_name: str):
        """Delete a group in the same admin context it was created in, leaving the test's own
        session untouched.

        Args:
            group_name (str): The name of the group to delete.
        """
        admin_context.sumo_pages().admin_groups_flows.delete_group(group_name)
        if group_name in created_groups:
            created_groups.remove(group_name)

    yield SimpleNamespace(create=_create_group, delete=_delete_group)

    for group_name in created_groups:
        admin_context.sumo_pages().admin_groups_flows.delete_group(group_name,
                                                                   ignore_missing=True)
