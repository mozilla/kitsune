import TomSelect from "tom-select";
import "sumo/scss/components/_tom-select.scss";

const DESKTOP = ["windows", "macos", "linux"];

export function init(form) {
  const group = form.querySelector("[data-os-fields]");
  if (!group) return;

  const release = group.querySelector("#id_os_release");
  const other = group.querySelector("#id_os_other");
  const part = (name) => group.querySelector(`[data-os-part="${name}"]`);
  const familyRadio = (value) => group.querySelector(`input[name="os_family"][value="${value}"]`);
  const family = () => group.querySelector('input[name="os_family"]:checked')?.value || "";
  const initialRelease = release.value;

  const select = new TomSelect(release, {
    allowEmptyOption: true,
    wrapperClass: "ts-wrapper os-release",
    refreshThrottle: 0,
    searchField: ["text", "keywords"],
    // Catalog order keeps a release's rows together, newest first; unnamed, $score would sort first.
    sortField: [{ field: "$order" }, { field: "$score" }],
    persist: false,
    createFilter: (input) => input.trim().length > 0,
    create(input) {
      select.removeOption("other", true);
      other.value = input.trim();
      return { value: "other", text: other.value };
    },
    render: {
      option_create: (data, escape) =>
        // L10n: Last choice in the searchable list of operating system versions: use the text as typed.
        `<div class="create">${escape(interpolate(gettext("Use “%s”"), [data.input]))}</div>`,
    },
  });
  // Typing replaces the server's "Not listed" choice, which stays only for browsers without JavaScript.
  const options = Object.values(select.options).filter((option) => option.value !== "other");
  select.removeOption("other", true);
  // The list only ever holds the chosen platform's releases, so a platform header would repeat its button.
  select.clearOptionGroups();

  // Keep your own text as the last choice, in keyboard order too, and drop "No results" beside it.
  select.hook("after", "refreshOptions", () => {
    const create = select.dropdown_content.querySelector(".create");
    if (create) {
      select.dropdown_content.querySelector(".no-results")?.remove();
      select.dropdown_content.append(create);
    }
  });

  const describedBy = release.getAttribute("aria-describedby");
  if (describedBy) select.control_input.setAttribute("aria-describedby", describedBy);
  // Typed text becomes os_other, so it gets the same limit.
  select.control_input.maxLength = other.maxLength;

  const updateTyping = () => select.wrapper.classList.toggle("is-typing", Boolean(select.control_input.value));
  select.control_input.addEventListener("input", updateTyping);
  for (const event of ["change", "blur", "dropdown_close"]) select.on(event, updateTyping);

  function filterReleases(chosenFamily) {
    select.clearOptions();
    for (const option of options) {
      if (!chosenFamily || !option.family || option.family === chosenFamily) select.addOption(option);
    }
    select.refreshOptions(false);
  }

  function showParts(chosenFamily) {
    part("release").hidden = !DESKTOP.includes(chosenFamily);
    part("other").hidden = chosenFamily !== "other";
  }

  group.addEventListener("change", (event) => {
    if (event.target.name !== "os_family") return;
    select.clear(true);
    other.value = "";
    filterReleases(family());
    showParts(family());
  });
  release.addEventListener("change", () => {
    if (release.value !== "other") other.value = "";
  });

  // A redisplayed form submitted without JavaScript can carry the platform, version and typed text apart.
  const releaseFamily = options.find((option) => option.value === initialRelease)?.family;
  const impliedRadio = !family() && familyRadio(releaseFamily || (other.value && "other"));
  if (impliedRadio) impliedRadio.checked = true;
  filterReleases(family());
  const typed = Boolean(other.value) && DESKTOP.includes(family()) && !releaseFamily;
  if (typed) select.addOption({ value: "other", text: other.value });
  select.setValue(typed ? "other" : initialRelease, true);
  showParts(family());
}
