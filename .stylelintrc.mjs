import fs from "node:fs";
import path from "node:path";

// Stylelint only looks for packages next to this file. The pre-commit hook keeps
// its own copies elsewhere (NODE_PATH), so look there first, then in node_modules.
const folders = [
  ...(process.env.NODE_PATH ?? "").split(path.delimiter).filter(Boolean),
  path.join(import.meta.dirname, "node_modules"),
];

// Returns the full path of a package's main file.
function find(name) {
  for (const folder of folders) {
    const manifest = path.join(folder, name, "package.json");
    if (!fs.existsSync(manifest)) {
      continue;
    }
    const pkg = JSON.parse(fs.readFileSync(manifest, "utf8"));
    let entry = pkg.exports ?? pkg.main ?? "index.js";
    // "exports" can be nested, e.g. {".": {"import": "./index.mjs"}}.
    while (typeof entry === "object") {
      entry = entry["."] ?? entry.import ?? entry.require ?? entry.default;
    }
    return path.join(folder, name, entry);
  }
  throw new Error(`Cannot find "${name}". Run "npm ci", or commit through pre-commit.`);
}

export default {
  "extends": find("stylelint-config-recommended-scss"),
  "plugins": [
    find("stylelint-order"),
    find("@stylistic/stylelint-plugin")
  ],
  "defaultSeverity": "warning",
  "rules": {
    "@stylistic/indentation": 2,
    "no-descending-specificity": null,
    "no-empty-source": null,
    "font-family-no-duplicate-names": null,
    "font-family-no-missing-generic-family-keyword": null,
    "order/order": [
      "dollar-variables",
      "custom-properties",
      "declarations"
    ],
    "order/properties-order": [
      "appearance",
      "position",
      "top",
      "right",
      "bottom",
      "left",
      "z-index",
      "display",
      "box-sizing",
      "float",
      "order",
      "flex",
      "flex-direction",
      "flex-flow",
      "justify-content",
      "align-content",
      "align-items",
      "align-self",
      "margin",
      "margin-top",
      "margin-right",
      "margin-bottom",
      "margin-left",
      "padding",
      "padding-top",
      "padding-right",
      "padding-bottom",
      "padding-left",
      "width",
      "min-width",
      "max-width",
      "height",
      "min-height",
      "max-height",
      "box-shadow",
      "border",
      "border-top",
      "border-right",
      "border-bottom",
      "border-left",
      "border-color",
      "border-image",
      "border-radius",
      "border-width",
      "background",
      "background-image",
      "background-color",
      "background-position",
      "background-repeat",
      "background-size",
      "background-attachment",
      "mask",
      "mask-image",
      "mask-position",
      "mask-repeat",
      "mask-size",
      "font",
      "font-family",
      "font-size",
      "font-style",
      "font-weight",
      "line-height",
      "text-align",
      "text-decoration",
      "text-overflow",
      "text-transform",
      "white-space",
      "vertical-align",
      "color",
      "overflow",
      "clip",
      "content"
    ],
    "color-no-hex": [true, { "severity": "error" }],
    "color-named": ["never", { "severity": "error" }],
    "function-disallowed-list": [
      ["/^(rgba?|hsla?|hwb|lab|lch|oklab|oklch|color|color-mix|light-dark)$/i"],
      { "severity": "error" }
    ],
    "declaration-property-value-disallowed-list": [
      {
        "/.*/": [
          "/var\\(\\s*--color-(?:[a-z-]+-\\d+|white|black|lavender)(?![\\w-])/i",
          "/\\w\\.color\\(/i",
          "/\\$color-/i",
          "/\\$colors(?![\\w-])/i",
          "/\\$(?:link-color|background-color|body-text-color|title-text-color|field-border(?!-radius)|select-bg|box-shadow-|button-border-color-focus)/i",
          "/var\\(\\s*[^,)]*,\\s*(?!\\s|var\\(|(?:transparent|currentcolor|none|inherit|initial|unset|revert|auto|normal|-?[\\d.]+(?:%|[a-z]+)?)\\s*\\))/i"
        ]
      },
      { "severity": "error" }
    ],
    "selector-disallowed-list": [
      ["/\\[\\s*data-theme/i"],
      { "severity": "error" }
    ]
  },
  "overrides": [
    {
      "files": ["svelte/**/*.svelte"],
      "customSyntax": find("postcss-html")
    },
    {
      "files": ["kitsune/sumo/static/sumo/scss/config/**/*.scss"],
      "rules": {
        "color-no-hex": null,
        "color-named": null,
        "function-disallowed-list": null,
        "declaration-property-value-disallowed-list": null,
        "selector-disallowed-list": null
      }
    },
    {
      "files": ["kitsune/sumo/static/sumo/scss/_theme.scss"],
      "rules": {
        "selector-disallowed-list": null
      }
    }
  ]
};
