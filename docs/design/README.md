# The interface

The app uses [Cloudscape](https://cloudscape.design), the open-source design system of AWS (Apache-2.0). It replaced Tailwind, shadcn/ui and lucide in 3.0. The mockups and the design notes of the versions before are in the git history of this folder.

## Rules

1. **Use a Cloudscape part before writing one.** Import each by its path, `@cloudscape-design/components/button`, never from the package root.
2. **Versions are exact** in `package.json`. The browser checks read parts of its markup, so an update is a change of its own.
3. **`src/app/globals.css` is only for what Cloudscape does not have:** the level meters, the live transcript, the thumbnails, a few layouts. Colors there are the variables at its top, each with a light and a dark value.
4. **Every list has pages, a page size and its total.** `components/common/data-table.tsx` does that, and remembers the size for each table.
5. **Details open beside the list,** in the side panel (`components/shell/side-panel.tsx`). A dialog is for a short form or a warning.
6. **Text is plain:** sentences in buttons and headers start with a capital and go on in lower case. An error says what did not happen, and what to do.
7. **Icons** are Cloudscape's. One without a text next to it has an `ariaLabel`.

## Where things are

| Path | What it holds |
|---|---|
| `src/app/page.tsx` | The frame: which page is shown, what is recorded, the open meeting |
| `src/lib/nav.ts` | The pages: name, icon and description. The menu and the page titles read it |
| `src/components/shell/` | Top bar, menu, messages, activity, side panel |
| `src/components/common/` | Parts that more than one page uses |
| `src/components/<page>-view.tsx` | A page. Its larger parts are in the folder with the page's name |
| `src/lib/guide.ts` | The text of the usage guide. A changed screen changes it too |
| `src/lib/tour.ts` | The text of the tour at the first launch |

## What to know about Cloudscape

- `SpaceBetween`, `ColumnLayout` and `Grid` take a fragment for one child. Wrap a group in its own `SpaceBetween`.
- `Alert` is not read out by a screen reader when it appears. Use `common/alerted.tsx`.
- `Flashbar` moves the keyboard to an item with the role `alert`. Ours have the role `status`.
- A `Button` with `loading` is disabled, and drops the focus. Two buttons that take turns need a `key` each, and `lib/use-kept-focus.ts` keeps the keyboard there.
- `Modal` closes on a press beside it. With something typed in it, ignore the reason `overlay`.
- Sort functions for a table have to be the same function at every render. Define them outside the component.

## Tables

`common/data-table.tsx` measures its room. When the columns do not fit, the least important ones move to a small line under the name, so a table never runs off the page. In a `Column` (`lib/fit-columns.ts`):

- `minWidth` is the least it needs, 120 by default. A date with a time needs 165.
- `rank` says how important it is. The lowest rank moves first, from the right. The name and the actions never move.
- `brief` is what stands under the name instead, when the cell alone would not be clear there.
- `whole` keeps a text from being cut after three lines. Use it where no details view has the full text.

While columns are moved, the table's preferences offer the order.

## Light and dark

`src/lib/theme.ts` sets two classes: `awsui-dark-mode` on the body for Cloudscape, and `dark` on the page for `globals.css`. `public/theme-init.js` does the same before the first paint, so that a dark window does not flash white.

## How it is checked

- `npm test` runs the unit tests of `src/lib`.
- `tools/ui-harness/flows.mjs` clicks through every page in a real browser, on the real backend with made-up meetings. See its README.
- `tools/ui-harness/layout.mjs` looks for anything that does not fit, on every page at three window sizes, with long names and visible scrollbars.
- For a new page, run [axe](https://github.com/dequelabs/axe-core) on it in light and dark.
