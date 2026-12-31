import { defineConfig } from "vitepress";

const repository = "https://github.com/techcode-io/terranova";
const base = "/terranova/";
const site = `https://techcode-io.github.io${base}`;
const description =
  "Manage Terraform and OpenTofu root modules at scale: shared configuration without modules, cross-module variables, parallel runs and plans scoped to what changed.";

export default defineConfig({
  title: "terranova",
  description,
  base,
  cleanUrls: true,
  lastUpdated: true,
  sitemap: { hostname: site },
  markdown: {
    theme: { light: "vitesse-light", dark: "vitesse-dark" },
  },
  head: [
    ["link", { rel: "icon", type: "image/svg+xml", href: `${base}logo.svg` }],
    ["meta", { name: "theme-color", content: "#b0461c" }],
  ],
  // Canonical URL and social card of each page
  transformHead({ page, title, description }) {
    if (page === "404.md") return [];
    const url = site + page.replace(/(^|\/)index\.md$/, "$1").replace(/\.md$/, "");
    return [
      ["link", { rel: "canonical", href: url }],
      ["meta", { property: "og:type", content: "website" }],
      ["meta", { property: "og:site_name", content: "terranova" }],
      ["meta", { property: "og:title", content: title }],
      ["meta", { property: "og:description", content: description }],
      ["meta", { property: "og:url", content: url }],
      ["meta", { property: "og:image", content: `${site}social-card.png` }],
      ["meta", { name: "twitter:card", content: "summary_large_image" }],
    ];
  },
  themeConfig: {
    logo: "/logo.svg",
    nav: [
      { text: "📖 Guide", link: "/guide/getting-started", activeMatch: "/guide/" },
      { text: "🍳 Recipes", link: "/recipes/", activeMatch: "/recipes/" },
      { text: "🧾 Reference", link: "/reference/cli", activeMatch: "/reference/" },
      { text: "📝 Releases", link: `${repository}/releases` },
    ],
    sidebar: [
      {
        text: "👋 Introduction",
        items: [
          { text: "Getting started", link: "/guide/getting-started" },
          { text: "Installation", link: "/guide/installation" },
          { text: "Why terranova", link: "/guide/why-terranova" },
        ],
      },
      {
        text: "🧳 Migration",
        items: [
          { text: "Coming from plain Terraform", link: "/migration/from-terraform" },
          { text: "Coming from Terragrunt", link: "/migration/from-terragrunt" },
        ],
      },
      {
        text: "📖 Guide",
        items: [
          { text: "Resource groups", link: "/guide/resource-groups" },
          { text: "Shared dependencies", link: "/guide/shared-dependencies" },
          { text: "State location", link: "/guide/state" },
          { text: "Planning and applying", link: "/guide/plan-and-apply" },
          { text: "Importing variables", link: "/guide/imports" },
          { text: "Scoping to changes", link: "/guide/auto-scope" },
          { text: "Runbooks", link: "/guide/runbooks" },
          { text: "Terraform and OpenTofu versions", link: "/guide/engines" },
          { text: "Generated documentation", link: "/guide/generated-docs" },
          { text: "Moving a resource group", link: "/guide/moving" },
        ],
      },
      {
        text: "🍳 Recipes",
        link: "/recipes/",
        items: [
          { text: "Plan only what a pull request changes", link: "/recipes/pull-request-plans" },
          { text: "Detect drift on a schedule", link: "/recipes/drift-detection" },
          { text: "Share a provider without modules", link: "/recipes/share-a-provider" },
          { text: "Smoke test after an apply", link: "/recipes/smoke-test" },
          { text: "Upgrade Terraform gradually", link: "/recipes/upgrade-terraform" },
          { text: "Try OpenTofu on one group", link: "/recipes/try-opentofu" },
        ],
      },
      {
        text: "🧾 Reference",
        items: [
          { text: "CLI", link: "/reference/cli" },
          { text: "Manifest", link: "/reference/manifest" },
        ],
      },
    ],
    socialLinks: [{ icon: "github", link: repository }],
    editLink: {
      pattern: `${repository}/edit/main/docs/:path`,
      text: "Edit this page on GitHub",
    },
    search: { provider: "local" },
    footer: {
      message: "Released under the Apache-2.0 license.",
    },
  },
});
