import { expect } from "chai";

import { init } from "sumo/js/os-fields";

const FAMILIES = ["windows", "macos", "linux", "android", "ios", "other"];
const LINUX = ["", "debian-12", "debian-12:x64", "debian-9", "rhel-9", "ubuntu-24.04", "ubuntu-24.04:arm64"];

describe("os-fields", () => {
  let form;
  let release;

  function render({ family = "", releaseValue = "", other = "" } = {}) {
    const radios = FAMILIES.map((value, i) => `
      <input type="radio" name="os_family" id="id_os_family_${i}" value="${value}"${value === family ? " checked" : ""}>
      <label for="id_os_family_${i}">${value}</label>`).join("");
    const option = (value, osFamily, keywords, label) =>
      `<option value="${value}" data-family="${osFamily}" data-keywords="${keywords}">${label}</option>`;
    document.body.innerHTML = `
      <form>
        <ul>
          <li data-os-fields>
            <fieldset>
              <div>${radios}</div>
              <div data-os-part="release">
                <label for="id_os_release">Version</label>
                <select id="id_os_release" name="os_release">
                  <option value="">Not sure</option>
                  <optgroup label="Windows">
                    ${option("windows-11", "windows", "win11", "Windows 11")}
                    ${option("windows-11:x64", "windows", "win11 64-bit x86_64 amd64", "Windows 11 x64")}
                    ${option("windows-10:x86", "windows", "win10 32-bit i386 i686", "Windows 10 x86")}
                  </optgroup>
                  <optgroup label="macOS">${option("macos-15", "macos", "sequoia", "macOS 15 Sequoia")}</optgroup>
                  <optgroup label="Linux">
                    ${option("ubuntu-24.04", "linux", "noble", "Ubuntu 24.04 LTS")}
                    ${option("ubuntu-24.04:arm64", "linux", "noble aarch64", "Ubuntu 24.04 LTS ARM64")}
                    ${option("debian-12", "linux", "bookworm", "Debian 12")}
                    ${option("debian-12:x64", "linux", "bookworm 64-bit x86_64 amd64", "Debian 12 x64")}
                    ${option("debian-9", "linux", "stretch", "Debian 9")}
                    ${option("rhel-9", "linux", "rhel", "Red Hat Enterprise Linux 9")}
                  </optgroup>
                  <option value="other">Not listed</option>
                </select>
              </div>
              <div data-os-part="other"><input id="id_os_other" name="os_other" maxlength="100" value="${other}"></div>
            </fieldset>
          </li>
        </ul>
      </form>`;
    form = document.querySelector("form");
    release = form.querySelector("#id_os_release");
    release.value = releaseValue;
  }

  function chooseFamily(value) {
    const radio = form.querySelector(`input[name="os_family"][value="${value}"]`);
    radio.checked = true;
    radio.dispatchEvent(new window.Event("change", { bubbles: true }));
  }

  function type(text) {
    const input = release.tomselect.control_input;
    input.focus();
    input.value = text;
    input.dispatchEvent(new window.Event("input", { bubbles: true }));
  }

  function pressEnter() {
    release.tomselect.control_input.dispatchEvent(new window.KeyboardEvent("keydown", {
      key: "Enter", keyCode: 13, bubbles: true,
    }));
  }

  const submitted = () => Object.fromEntries(
    [...new window.FormData(form)].filter(([name]) => name.startsWith("os_")),
  );
  const shown = (name) => !form.querySelector(`[data-os-part="${name}"]`).hidden;
  const choices = () => [...release.tomselect.dropdown_content.querySelectorAll("[data-selectable]")]
    .map((choice) => choice.textContent.trim());
  const found = (query) => release.tomselect.search(query).items.map((item) => item.id).sort();

  afterEach(() => {
    release?.tomselect?.destroy();
    document.body.innerHTML = "";
    release = null;
  });

  it("shows the version box only for a platform with versions, and the name field for Other", () => {
    render();
    init(form);
    expect([shown("release"), shown("other")]).to.deep.equal([false, false]);

    for (const [family, parts] of [
      ["windows", [true, false]],
      ["macos", [true, false]],
      ["linux", [true, false]],
      ["android", [false, false]],
      ["ios", [false, false]],
      ["other", [false, true]],
    ]) {
      chooseFamily(family);
      expect([shown("release"), shown("other")], family).to.deep.equal(parts);
    }
  });

  it("searches only the chosen platform's releases, keeping catalog order", () => {
    render();
    init(form);

    chooseFamily("linux");
    expect(Object.keys(release.tomselect.options).sort()).to.deep.equal(LINUX);
    expect(release.tomselect.search("deb").items.map((item) => item.id)).to.deep.equal(
      ["debian-12", "debian-12:x64", "debian-9"],
    );
    expect(found("aarch64")).to.deep.equal(["ubuntu-24.04:arm64"]);
    expect(found("win11")).to.deep.equal([]);

    type("ubuntu arm");
    expect(release.tomselect.dropdown_content.querySelector(".optgroup-header")).to.equal(null);
    pressEnter();
    expect(submitted()).to.include({ os_family: "linux", os_release: "ubuntu-24.04:arm64", os_other: "" });
  });

  it("offers typed text after the matching releases and submits it as the version", () => {
    render();
    init(form);
    chooseFamily("linux");
    type("Red");
    expect(choices()).to.deep.equal(["Red Hat Enterprise Linux 9", "Use “Red”"]);
    type("Slackware 15");
    expect(choices()).to.deep.equal(["Use “Slackware 15”"]);
    expect(release.tomselect.dropdown_content.querySelector(".no-results")).to.equal(null);
    pressEnter();
    expect(submitted()).to.include({ os_release: "other", os_other: "Slackware 15" });

    type("Gentoo");
    pressEnter();
    expect(submitted()).to.include({ os_release: "other", os_other: "Gentoo" });
    expect(release.tomselect.getItem("other").textContent.trim()).to.equal("Gentoo");

    release.tomselect.setValue("rhel-9");
    expect(submitted()).to.include({ os_release: "rhel-9", os_other: "" });
  });

  it("hides the chosen release only while a search is typed", () => {
    render();
    init(form);
    chooseFamily("linux");
    release.tomselect.setValue("ubuntu-24.04");
    const wrapper = release.tomselect.wrapper;

    type("red");
    expect(wrapper.classList.contains("is-typing")).to.equal(true);
    pressEnter();
    expect(submitted().os_release).to.equal("rhel-9");
    expect(wrapper.classList.contains("is-typing")).to.equal(false);
  });

  it("clears the release and any typed text when the platform changes", () => {
    render();
    init(form);
    chooseFamily("windows");
    type("Windows 8.1");
    pressEnter();

    chooseFamily("linux");
    expect(submitted()).to.include({ os_release: "", os_other: "" });
    chooseFamily("windows");
    expect(release.tomselect.getValue()).to.equal("");
  });

  it("redisplays bound details, showing what will be submitted", () => {
    for (const [bound, expected] of [
      [
        { family: "linux", releaseValue: "ubuntu-24.04:arm64" },
        { os_family: "linux", os_release: "ubuntu-24.04:arm64" },
      ],
      [
        { family: "linux", releaseValue: "other", other: "Slackware 15" },
        { os_release: "other", os_other: "Slackware 15" },
      ],
      [
        { family: "linux", other: "Slackware 15" },
        { os_family: "linux", os_release: "other", os_other: "Slackware 15" },
      ],
      [{ family: "other", other: "FreeBSD 14" }, { os_family: "other", os_other: "FreeBSD 14" }],
      [{ other: "FreeBSD 14" }, { os_family: "other", os_other: "FreeBSD 14" }],
      [{ releaseValue: "debian-12" }, { os_family: "linux", os_release: "debian-12" }],
    ]) {
      render(bound);
      init(form);
      const label = JSON.stringify(bound);
      expect(submitted(), label).to.include(expected);
      expect(shown("release"), label).to.equal(expected.os_family !== "other");
      expect(shown("other"), label).to.equal(expected.os_family === "other");
      release.tomselect.destroy();
    }
  });

  it("leaves disabled OS fields alone", () => {
    render();
    form.innerHTML = '<input type="hidden" id="id_os_family" name="os_family" value="">';
    release = null;

    init(form);

    expect(form.querySelector(".ts-wrapper")).to.equal(null);
  });
});
