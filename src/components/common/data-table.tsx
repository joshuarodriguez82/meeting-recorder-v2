"use client";

import { Fragment, useCallback, useState, type ReactNode } from "react";
import { useCollection } from "@cloudscape-design/collection-hooks";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import CollectionPreferences from "@cloudscape-design/components/collection-preferences";
import Header from "@cloudscape-design/components/header";
import FormField from "@cloudscape-design/components/form-field";
import Pagination from "@cloudscape-design/components/pagination";
import Select from "@cloudscape-design/components/select";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table from "@cloudscape-design/components/table";
import TextFilter from "@cloudscape-design/components/text-filter";
import { fitColumns, roomFor, steadyWidth, type Column } from "@/lib/fit-columns";
import { counted, loadPageSize, PAGE_SIZES, savePageSize } from "@/lib/table-prefs";

export interface DataTableProps<T> {
  /** Names this table's saved page size. */
  id: string;
  title: string;
  description?: string;
  /** What a row is: ["decision", "decisions"]. */
  noun: readonly [string, string];
  /** Rows after the view's own filters, `total` before them. */
  items: T[];
  total?: number;
  rowId: (item: T) => string;
  columns: Column<T>[];
  defaultSort?: { columnId: string; descending?: boolean };
  /** Everything the find box looks through for a row. Without it there
   *  is no find box. */
  searchText?: (item: T) => string;
  searchPlaceholder?: string;
  /** The view's own filters, beside the find box. */
  filters?: ReactNode;
  /** What those filters are set to, "" for nothing; `onClearFilters`
   *  undoes it. A change goes back to the first page. */
  filterKey?: string;
  onClearFilters?: () => void;
  /** What the rows were asked for with, where it hides none of them.
   *  A change goes back to the first page too. */
  pageKey?: string;
  actions?: ReactNode;
  loading?: boolean;
  /** Said when there are no rows at all. */
  empty: string;
  /** The row whose details are open. */
  activeId?: string | null;
  /** One part of a page, under a title of its own. */
  section?: boolean;
  /** Under the table, inside its frame. */
  footer?: ReactNode;
  /** No find box or pages while every row fits on the smallest page. */
  plainWhenShort?: boolean;
  /** Without a frame, for a table in a dialog. */
  embedded?: boolean;
  /** Rows can be chosen, on every page. */
  selection?: { ids: ReadonlySet<string>; onChange: (ids: Set<string>) => void; nameOf: (item: T) => string };
}

/** What of the width is the frame's and the check boxes'. */
const FRAME = 44;
const CHOOSE = 56;

/** How wide it is, known before it is first painted. */
function useWidth() {
  const [width, setWidth] = useState<number | null>(null);
  const ref = useCallback((box: HTMLDivElement | null) => {
    if (!box) return;
    let frame = 0;
    const measure = () => setWidth((was) => steadyWidth(was, box.clientWidth));
    measure();
    // Drawn anew within the observer's own turn, it would observe again.
    const seen = new ResizeObserver(() => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(measure);
    });
    seen.observe(box);
    return () => { cancelAnimationFrame(frame); seen.disconnect(); };
  }, []);
  return [ref, width] as const;
}

/** A cell for the line under the name, or nothing. */
function brief<T>(c: Column<T>, item: T): ReactNode {
  const value = c.brief ? c.brief(item) : c.cell(item);
  if (!value || value === "-") return null;
  if (typeof value !== "number") return value;
  // A number alone says nothing: "1 open action", "2 open actions".
  const what = String(c.header).toLowerCase();
  return `${value} ${value === 1 ? what.replace(/s$/, "") : what}`;
}

/** The cells there was no room for. */
function Moved<T>({ columns, item }: { columns: Column<T>[]; item: T }) {
  const said = columns.map((c) => ({ id: c.id, whole: c.whole, value: brief(c, item) }))
    .filter((c) => c.value);
  const short = said.filter((c) => !c.whole);
  return (
    <>
      {said.filter((c) => c.whole).map((c) => <Box key={c.id} variant="small" display="block">{c.value}</Box>)}
      {short.length > 0 && (
        <Box variant="small" display="block">
          <span className="moved">
            {short.map((c, i) => <Fragment key={c.id}>{i > 0 && " · "}{c.value}</Fragment>)}
          </span>
        </Box>
      )}
    </>
  );
}

/** What it can be sorted by, for when a column with its arrow is gone. */
const sorts = <T,>(columns: Column<T>[]) => columns
  .filter((c) => c.sortingField || c.sortingComparator)
  .flatMap((c) => [
    { value: `${c.id}|up`, label: `${c.header}, ascending` },
    { value: `${c.id}|down`, label: `${c.header}, descending` },
  ]);

/**
 * The app's table: find, filter, sort, pages with their numbers, and how
 * many rows to a page. A view brings its rows and columns.
 */
export function DataTable<T>({
  id, title, description, noun, items, total = items.length, rowId, columns,
  defaultSort, searchText, searchPlaceholder, filters, filterKey = "", pageKey = "",
  onClearFilters, actions, loading = false, empty, activeId, section = false, footer,
  plainWhenShort = false, embedded = false, selection,
}: DataTableProps<T>) {
  // Views mount after start-up, never at build time, so storage is there.
  const [pageSize, setPageSize] = useState(() => loadPageSize(id));
  const sortColumn = columns.find((c) => c.id === defaultSort?.columnId);

  const {
    items: page, actions: collection, collectionProps, filterProps,
    paginationProps, filteredItemsCount = 0,
  } = useCollection(items, {
    filtering: {
      filteringFunction: (item, text) =>
        !searchText || searchText(item).toLowerCase().includes(text.trim().toLowerCase()),
    },
    pagination: { pageSize },
    sorting: sortColumn
      ? { defaultState: { sortingColumn: sortColumn, isDescending: defaultSort?.descending } }
      : {},
  });
  const asked = `${filterKey}\n${pageKey}`;
  const [shownKey, setShownKey] = useState(asked);
  if (asked !== shownKey) {
    setShownKey(asked);
    collection.setCurrentPage(1);
  }
  const searching = !!filterProps.filteringText;
  // With no rows at all it is not the filters that hide them.
  const narrowed = total > 0 && (searching || !!filterKey);
  const shown = searching ? filteredItemsCount : items.length;
  const [ref, width] = useWidth();
  const { shown: fitting, moved } = fitColumns(columns, width === null ? null
    : width - (embedded || !section ? 0 : FRAME) - (selection ? CHOOSE : 0));
  const sortable = moved.length > 0 ? sorts(columns) : [];
  const { sortingColumn, sortingDescending } = collectionProps;
  const sortedBy = columns.find((c) => sortingColumn && (c.sortingComparator
    ? c.sortingComparator === sortingColumn.sortingComparator
    : c.sortingField && c.sortingField === sortingColumn.sortingField))?.id;
  const plain = plainWhenShort && !narrowed && total <= PAGE_SIZES[0];

  return (
    <div ref={ref} className="data-table">
      <Table<T>
        {...collectionProps}
        items={page}
        columnDefinitions={fitting.map((c) => ({
          ...c,
          ...(c.width === undefined && { minWidth: roomFor(c) }),
          cell: (item: T) => {
            const value = c.cell(item);
            const text = typeof value === "string" && !c.whole
              ? <div className="cell-text" title={value.length > 40 ? value : undefined}>{value}</div> : value;
            return c.isRowHeader ? <>{text}<Moved columns={moved} item={item} /></> : text;
          },
        }))}
        trackBy={rowId}
        variant={embedded ? "embedded" : section ? "container" : "full-page"}
        stickyHeader={!section && !embedded}
        footer={footer}
        wrapLines
        loading={loading}
        loadingText={`Loading ${noun[1]}`}
        {...(selection ? {
          selectionType: "multi" as const,
          // All of them, also those on another page or not found by the search.
          selectedItems: items.filter((i) => selection.ids.has(rowId(i))),
          onSelectionChange: ({ detail }) => selection.onChange(new Set(detail.selectedItems.map(rowId))),
          ariaLabels: {
            selectionGroupLabel: `Choose ${noun[1]}`,
            allItemsSelectionLabel: () => `Choose every ${noun[0]} on this page`,
            itemSelectionLabel: (_, item) => selection.nameOf(item),
          },
        } : { selectedItems: page.filter((i) => rowId(i) === activeId) })}
        header={(
          <Header
            variant={embedded ? "h3" : section ? "h2" : "h1"}
            description={description}
            counter={narrowed ? `(${shown}/${total})` : `(${total})`}
            actions={actions}
          >
            {title}
          </Header>
        )}
        filter={!plain && (searchText || filters) && (
          <SpaceBetween direction="horizontal" size="xs">
            {searchText && (
              <TextFilter
                {...filterProps}
                filteringPlaceholder={searchPlaceholder}
                filteringAriaLabel={searchPlaceholder}
                countText={counted(filteredItemsCount, noun)}
              />
            )}
            {filters}
          </SpaceBetween>
        )}
        pagination={!plain && (
          <Pagination
            {...paginationProps}
            ariaLabels={{
              nextPageLabel: "Next page",
              previousPageLabel: "Previous page",
              pageLabel: (n) => `Page ${n}`,
            }}
          />
        )}
        preferences={(!plain || sortable.length > 0) && (
          <CollectionPreferences
            title="Preferences"
            confirmLabel="Confirm"
            cancelLabel="Cancel"
            preferences={{ pageSize, custom: sortedBy && `${sortedBy}|${sortingDescending ? "down" : "up"}` }}
            pageSizePreference={{
              title: "Rows per page",
              options: PAGE_SIZES.map((n) => ({ value: n, label: counted(n, noun) })),
            }}
            {...(sortable.length > 0 && {
              customPreference: (value: string | undefined, set: (value: string) => void) => (
                <FormField label="Sort by">
                  <Select
                    selectedOption={sortable.find((o) => o.value === value) ?? null}
                    options={sortable}
                    placeholder="Pick a column"
                    onChange={({ detail }) => set(detail.selectedOption.value ?? "")}
                  />
                </FormField>
              ),
            })}
            onConfirm={({ detail }) => {
              const [by, way] = String(detail.custom ?? "").split("|");
              const column = columns.find((c) => c.id === by);
              if (column) collection.setSorting({ sortingColumn: column, isDescending: way === "down" });
              const size = detail.pageSize ?? pageSize;
              setPageSize(size);
              savePageSize(id, size);
            }}
          />
        )}
        empty={(
          <Box textAlign="center" padding={{ vertical: "l" }}>
            <SpaceBetween size="s">
              <Box color="text-body-secondary">
                {narrowed ? `No ${noun[1]} match.` : empty}
              </Box>
              {narrowed && (
                <Button
                  onClick={() => {
                    collection.setFiltering("");
                    onClearFilters?.();
                  }}
                >
                  Show all
                </Button>
              )}
            </SpaceBetween>
          </Box>
        )}
      />
    </div>
  );
}
