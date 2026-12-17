import { expect } from "chai";

import "sumo/js/wiki_search";

describe("sumo/wiki_search", () => {
  const submittedRelatedDocuments = () =>
    [
      ...document.querySelectorAll(
        '#related-docs-list input[name="related_documents"]:checked'
      ),
    ].map((input) => input.value);

  beforeEach(() => {
    document.body.className = "edit_metadata";
    document.body.innerHTML = `
      <form data-document-id="1">
        <select id="search-related">
          <option value="2" selected>Article B</option>
          <option value="3" selected>Article C</option>
        </select>
        <div id="related-docs-list"></div>
      </form>`;
    document.dispatchEvent(new window.Event("DOMContentLoaded"));
  });

  afterEach(() => {
    document.body.className = "";
    document.body.innerHTML = "";
  });

  it("lists each related document once when the page loads", () => {
    expect(submittedRelatedDocuments().sort()).to.deep.equal(["2", "3"]);
    expect(document.querySelectorAll("#related-docs-list li")).to.have.length(2);
  });

  it("submits no related documents after all of them are removed", () => {
    const tomSelect = document.getElementById("search-related").tomselect;

    tomSelect.removeItem("2");
    expect(submittedRelatedDocuments()).to.deep.equal(["3"]);

    tomSelect.removeItem("3");
    expect(submittedRelatedDocuments()).to.deep.equal([]);
    expect(document.querySelector("#related-docs-list .empty-message")).to.not.equal(null);
  });
});
