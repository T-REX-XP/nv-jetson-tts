---
name: Jetson TTS
description: A Studio slate workspace for audiobook production and distributed speech synthesis.
colors:
  accent: "#4b4ac6"
  accent-hover: "#3938b2"
  accent-soft: "#ececfc"
  accent-ink: "#34339e"
  accent-dark: "#8884ee"
  accent-hover-dark: "#a19cf7"
  accent-soft-dark: "#32365b"
  accent-ink-dark: "#c2bfff"
  success: "#10734c"
  success-bg: "#e3f5ec"
  warning: "#a05b13"
  warning-bg: "#fff0d9"
  danger: "#be344a"
  danger-bg: "#fcebf0"
  success-dark: "#66d5a5"
  success-bg-dark: "#21483e"
  warning-dark: "#f2b76e"
  warning-bg-dark: "#4b3825"
  danger-dark: "#f38ca0"
  danger-bg-dark: "#4c2938"
  bg: "#f4f6fb"
  surface: "#ffffff"
  surface-alt: "#f8f9fc"
  ink: "#172238"
  muted: "#58667b"
  subtle: "#616f83"
  line: "#dce1ea"
  line-strong: "#bec8d8"
  sidebar: "#192231"
  sidebar-text: "#dbe2ef"
  sidebar-muted: "#9aabc1"
  sidebar-line: "#344052"
  sidebar-active: "#363a61"
  bg-dark: "#151b27"
  surface-dark: "#1f2938"
  surface-alt-dark: "#253041"
  surface-raised-dark: "#293447"
  ink-dark: "#edf1f8"
  muted-dark: "#b1bdd0"
  subtle-dark: "#9baac0"
  line-dark: "#394658"
  line-strong-dark: "#596980"
  sidebar-dark: "#101723"
  sidebar-text-dark: "#e3eaf5"
  sidebar-muted-dark: "#a4b1c6"
  sidebar-line-dark: "#303c4f"
  sidebar-active-dark: "#303957"
  on-accent-dark: "#11182a"
typography:
  headline:
    fontFamily: "\"IBM Plex Sans\", -apple-system, BlinkMacSystemFont, \"Segoe UI\", sans-serif"
    fontSize: "29px"
    fontWeight: 650
    lineHeight: 1.18
    letterSpacing: "-0.028em"
  title:
    fontFamily: "\"IBM Plex Sans\", -apple-system, BlinkMacSystemFont, \"Segoe UI\", sans-serif"
    fontSize: "18px"
    fontWeight: 630
    lineHeight: 1.3
    letterSpacing: "-0.015em"
  subtitle:
    fontFamily: "\"IBM Plex Sans\", -apple-system, BlinkMacSystemFont, \"Segoe UI\", sans-serif"
    fontSize: "15px"
    fontWeight: 630
  body:
    fontFamily: "\"IBM Plex Sans\", -apple-system, BlinkMacSystemFont, \"Segoe UI\", sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.5
  content:
    fontFamily: "\"IBM Plex Sans\", -apple-system, BlinkMacSystemFont, \"Segoe UI\", sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: "\"IBM Plex Sans\", -apple-system, BlinkMacSystemFont, \"Segoe UI\", sans-serif"
    fontSize: "12px"
    fontWeight: 570
  button:
    fontFamily: "\"IBM Plex Sans\", -apple-system, BlinkMacSystemFont, \"Segoe UI\", sans-serif"
    fontSize: "14px"
    fontWeight: 550
    lineHeight: 1.25
  caption:
    fontFamily: "\"IBM Plex Sans\", -apple-system, BlinkMacSystemFont, \"Segoe UI\", sans-serif"
    fontSize: "11px"
    fontWeight: 400
  metric:
    fontFamily: "\"IBM Plex Sans\", -apple-system, BlinkMacSystemFont, \"Segoe UI\", sans-serif"
    fontSize: "29px"
    fontWeight: 650
    lineHeight: 1.15
    letterSpacing: "-0.025em"
  book-text:
    fontFamily: "Georgia, \"Times New Roman\", serif"
    fontSize: "21px"
    fontWeight: 400
    lineHeight: 1.76
    letterSpacing: "0.002em"
rounded:
  chip: "5px"
  selectable: "6px"
  control: "7px"
  inset: "8px"
  brand: "10px"
  panel: "12px"
  dialog: "14px"
spacing:
  tiny: "4px"
  xs: "6px"
  compact: "8px"
  sm: "10px"
  field: "12px"
  mobile-gutter: "14px"
  section: "18px"
  panel: "20px"
  desktop-gutter: "30px"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.surface}"
    typography: "{typography.button}"
    rounded: "{rounded.control}"
    padding: "8px 13px"
    height: "38px"
  button-primary-hover:
    backgroundColor: "{colors.accent-hover}"
  button-primary-dark:
    backgroundColor: "{colors.accent-dark}"
    textColor: "{colors.on-accent-dark}"
  button-outline:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    typography: "{typography.button}"
    rounded: "{rounded.control}"
    padding: "8px 13px"
    height: "38px"
  button-ghost:
    backgroundColor: "transparent"
    textColor: "{colors.muted}"
    typography: "{typography.button}"
    rounded: "{rounded.control}"
    padding: "8px 13px"
    height: "38px"
  input-text:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "9px 11px"
    height: "39px"
  nav-link:
    backgroundColor: "transparent"
    textColor: "{colors.sidebar-text}"
    rounded: "{rounded.control}"
    padding: "9px 10px"
    height: "40px"
  nav-link-active:
    backgroundColor: "{colors.sidebar-active}"
    textColor: "{colors.surface}"
  state-completed:
    backgroundColor: "{colors.success-bg}"
    textColor: "{colors.success}"
    rounded: "{rounded.chip}"
    padding: "4px 7px"
  state-running:
    backgroundColor: "{colors.accent-soft}"
    textColor: "{colors.accent-ink}"
    rounded: "{rounded.chip}"
    padding: "4px 7px"
  state-queued:
    backgroundColor: "{colors.warning-bg}"
    textColor: "{colors.warning}"
    rounded: "{rounded.chip}"
    padding: "4px 7px"
  state-failed:
    backgroundColor: "{colors.danger-bg}"
    textColor: "{colors.danger}"
    rounded: "{rounded.chip}"
    padding: "4px 7px"
  panel:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
    padding: "18px 20px"
  dialog:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.dialog}"
    padding: "22px"
  selected-clip:
    backgroundColor: "{colors.accent-soft}"
    textColor: "{colors.ink}"
    rounded: "{rounded.inset}"
    padding: "10px 12px"
  progress:
    backgroundColor: "{colors.line}"
    rounded: "{rounded.brand}"
    height: "6px"
---

# Design System: Jetson TTS

## Overview

**Creative North Star: "Studio slate"**

Studio slate is a calm production workspace where audiobook projects, synthesis jobs and processing-node telemetry share one visual language. A persistent dark graphite navigator frames a cool, light working canvas. Indigo emphasizes actions, selection and live work. Thin divisions, aligned metadata and compact controls preserve the order of information during long sessions.

The coordinated dark theme keeps the same hierarchy and state semantics. The interface favors clear page headings, resource-specific operations and compact lists with meaningful status and progress. Book covers and the dedicated reading paper give the book library its own material character within the working environment.

The visual direction was selected in the code-first direction roll `1593160f`.

**Key Characteristics:**

- Graphite navigation with a compact persistent top bar.
- Cool, bordered panels laid out on a slate-tinted canvas.
- Indigo selection and primary actions across light and dark themes.
- IBM Plex Sans with Ukrainian character coverage and tabular measurements.
- A shared line-icon vocabulary, descriptive status labels and actual book covers.

## Colors

The core palette is cool and restrained with a single indigo accent. The light theme is the initial default. Theme switching persists the user's selection across workspaces. Both themes use the same role names in the stylesheets.

### Primary

- **Electric Indigo** supplies primary buttons, selection borders, progress bars and functional icon accents. Indigo Wash and Indigo Ink pair for selected states and contextual links.
- **Luminous Indigo** and its associated hover, wash and ink values increase legibility against night surfaces.

### Semantic

Use the paired foreground and wash for state badges. Neutral indicates draft or idle, indigo indicates running work, green indicates completed or ready work, amber indicates queued or paused work, and rose indicates failed, blocked or offline work.

### Neutral

- **Slate Canvas** and **Night Canvas** frame the working surface. Paper White and Night Surface carry panels; inset surfaces distinguish table headers, metric groups and secondary content.
- **Graphite Navigation** keeps the persistent sidebar calm and visually distinct from the main workspace. Night Graphite Navigation preserves that separation in dark mode.
- Graphite Ink and Night Ink carry headings and primary content. Muted and subtle slate tones carry metadata, field labels and placeholders. Distinct divider and stronger control-border colors preserve hierarchy and discoverability.

**The Semantic State Rule.** Indigo indicates action, active work or selection. Green indicates ready or completed work. Amber describes waiting or paused work, and rose indicates failed, blocked or offline work. Pair color with a readable state label.

**The Paired Theme Rule.** Use the shared semantic CSS properties for app surfaces and controls. The dark theme changes the values of those roles together and uses deep ink on the luminous primary button.

## Typography

**Interface font** — IBM Plex Sans, served from the bundled Latin, Latin Extended, Cyrillic and Cyrillic Extended WOFF2 subsets, with the established platform fallback stack. The variable family supplies weights 400–700.

**Reading font** — Georgia, followed by Times New Roman and serif. This treatment is reserved for the book reading paper.

### Hierarchy

- **Headline** (29px, 650, line-height 1.18) for page and resource names; reduces to 25px on phones, with 24px in the Studio project heading.
- **Title** (18px, 630, line-height 1.3) for panel and section titles, and **subtitle** (15px, 630) for dense regions and lists.
- **Body** (14px default, 13px operational details) for forms, tables and descriptions. Paragraph leading is 1.5.
- **Label** (12px, 570) for controls. Captions and state text sit at 11–12px, with compact editor metadata reaching 10px.
- **Metric** (29px, 650, line-height 1.15) for the overview strip; other compact metrics use 14–21px. Tabular figures align changing values.
- **Book text** (21px default, 1.76 line-height), with user-selectable 17px, 25px and 29px sizes and a reading width capped at 750px. On phones the default reduces to 19px and 1.65 line-height.

**The Operational Type Rule.** Use IBM Plex Sans for the administrative interface and tabular figures for comparable telemetry, queue counts and production timing. Reserve the Georgia serif treatment for the actual book text.

## Layout

- Desktop shell uses a sticky 232px graphite sidebar and 60px sticky top bar, with a centered work area capped at 1900px. Desktop page padding is 27px 30px 42px. Header actions appear beside the page heading and wrap when space is constrained.
- The sidebar can collapse to a 70px icon rail. At widths of 761–1100px, the compact rail and 23px horizontal content padding apply automatically.
- At 760px and below, the shell becomes a single-column canvas with a 55px top bar, a short online-node count, a menu-triggered 260px off-canvas drawer and 18px 14px 32px content padding. The page heading and actions wrap above the work region, and toolbar search fields take the full row width.
- The spacing rhythm is compact within controls and rows (4–12px), with 15–22px between work regions. Standard panel headings and bodies use 18px 20px padding, reduced to 14px on phones.
- Paired panels and multi-column data groups collapse progressively. The overview's four-part metric strip becomes two-by-two at 980px, and the overview panels stack. Library cards become one column at 1000px. Voice controls and metrics reorganize at 1020px, while the comparison cards stack at 760px.
- Tables use a horizontally contained desktop grid with aligned headers and thin row rules. Responsive tables become stacked rows of labeled two-column metadata on phones, with the principal item and actions spanning the row.
- The Studio editor has distinct chapter, clip and inspector regions on wide screens. At 761–1180px, the chapter list becomes a selector above the clip list and inspector. At phone widths, the selector, scrollable clip list and full-width inspector stack in order.
- Book reader focus mode removes the surrounding chrome for an uninterrupted reading area while retaining reader actions.

## Elevation & Depth

App panels remain flat, using one-pixel slate borders and tonal inset surfaces. Only a selected segmented control, the physical book cover and a modal dialog use shadows. Sticky navigation and top bars establish structural depth by their fixed position and distinct fills.

### Shadow vocabulary

- Segmented selection — `0 1px 3px #10162c15`.
- Book cover — `0 2px 6px #10172a18`.
- Modal dialog — `0 18px 60px #10182d33`, accompanied by a dimmed backdrop (`#10182e80`).

**The Contained Depth Rule.** Separate work areas with tone, a thin divider and spacing. Reserve the substantial ambient shadow for the focused dialog.

## Shapes

- Main panels, metric strips and the reader workspace use a gentle 12px radius and a one-pixel line.
- Standard buttons and form controls use a 7px radius. Compact badges are softly rectangular (5px), with circular status dots. Selected chapter rows use 6px and inset surfaces or clips use 8px.
- Dialogs use a 14px radius. Covers use a 2:3 aspect ratio with 4px corners and object-fit cropping. The square wave brand mark uses 10px corners.
- Icons share the stroke-based SVG sprite in the web application. Normal icons are 20px with rounded caps and joins and a 1.7 stroke; control icons often reduce to 17px.

## Components

### Buttons

Filled indigo is the principal action. Standard controls have a minimum height of 38px (39px for mobile principal/outline actions), 8px 13px padding, 7px radius and weight 550. Outline buttons use the strong neutral border and surface fill, ghost and icon actions use transparent backgrounds. Dense row tools reduce to 34px. Danger controls pair a tinted rose background with rose text.

Hover interacts with the appropriate accent or inset surface. Keyboard focus uses a 2px accent outline with a 3px offset, disabled controls use 0.5 opacity, and button paint transitions run for 150ms. Reduced-motion mode removes transitions.

### Inputs and fields

Fields have a strong neutral border, surface fill, 7px radius, 9px 11px padding and a 39px minimum height. Labels sit above the fields, and placeholders use subtle text. Search adds a leading 17px line icon. Inputs and textareas use an accent caret; checkboxes and sliders use the accent color. Dense Studio inspector fields use 35px minimum height at desktop and 39px on phones. Validation and request errors are expressed as readable text with the danger role. Ordinary confirmations use the notice pattern.

### Cards and panels

Use one enclosing panel for related information and actions. Standard headers separate a section title, optional supporting description and scoped action from its contents with a line. Compact footers use the inset surface. Lists use shared row borders, local status and restrained secondary actions. The overview metric strip divides four readings with thin lines, and the other panels repeat this approach for production status and device telemetry.

### State chips and progress

State chips use 11px text, 4px 7px padding and a gentle 5px radius. Their semantic color wash and readable label make state differences scannable. Shared progress bars are 6px high, with an indigo fill against a neutral track. Chapter and reader indicators may use a thinner 3px bar. Use the actual known measurements or explicit idle/loading/error text.

### Navigation and tabs

The sidebar uses 40px-tall labeled rows, 19px line icons and 7px corners, grouped by function. The current page uses an indigo-slate surface and light text with `aria-current="page"`. The top bar combines a breadcrumb, health status and theme switch. The narrow-screen drawer includes a scrim and closes with Escape. Compact rail selection remains operable by icon and label.

Views within the same resource use the underline tab bar or compact segmented control. Active tabs carry indigo text and a 2px underline. Active segmented buttons carry a raised surface and an indigo label.

### Studio editor and library

Studio's chapter and clip selections pair an accent border with a quiet indigo background. The detail inspector keeps editable fields and rendering controls close to the selected clip. Book cards pair genuine covers with titles, descriptive metadata, crawl progress and local reader or Studio actions. Reader paper has sepia, white and night options independent of the application shell.

### Dialogs and feedback

The node enrollment panel uses the shared inline form and role options with a highlighted selected surface. Device cards use the common node metrics, status chips and expandable capability details. The toolbar retains a single primary enrollment action, and the same cards serve the coordinator, synthesis, storage and encoding roles.

Focused dialogs use the shared surface, 14px radius, 22px padding and ambient elevation, with the title and close action above the body and footer actions below. The notice pattern provides compact inline feedback near the operation. Empty states preserve the panel's position while showing useful context and an action when one is available.

## Do's and Don'ts

### Do

- Do use the shared color roles and keep comparable semantic states consistent in both themes.
- Do make the principal action visually dominant and keep resource-specific editing and secondary operations adjacent to their data.
- Do use the common page, panel, table, field, tab and progress patterns for administrative surfaces.
- Do retain visible focus, meaningful labels, real data states and narrow-screen control access.
- Do use real book covers in the library and comfortable serif typography in the reading workspace.

### Don't

- Don't introduce competing accent colors for ordinary navigation or secondary actions.
- Don't use decorative gradients or gratuitous elevation on operational panels.
- Don't use decorative artwork in job tables, node telemetry or the synthesis editor.
- Don't use arbitrary corner shapes, pill treatments for every control or unrelated icon families.
- Don't place multiple unrelated resource workflows in the same form or conceal primary row actions on narrow screens.
