"use client";

import { useState, type ReactNode } from "react";
import { useCollection } from "@cloudscape-design/collection-hooks";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import CollectionPreferences from "@cloudscape-design/components/collection-preferences";
import Header from "@cloudscape-design/components/header";
import Pagination from "@cloudscape-design/components/pagination";
import SpaceBetween from "@cloudscape-design/components/space-between";
import Table, { type TableProps } from "@cloudscape-design/components/table";
import TextFilter from "@cloudscape-design/components/text-filter";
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
  columns: TableProps.ColumnDefinition<T>[];
  defaultSort?: { columnId: string; descending?: boolean };
  /** Everything the find box looks through for a row. */
  searchText: (item: T) => string;
  searchPlaceholder: string;
  /** The view's own filters, beside the find box. */
  filters?: ReactNode;
  /** What those filters are set to, "" for nothing; `onClearFilters`
   *  undoes it. A change goes back to the first page. */
  filterKey?: string;
  onClearFilters?: () => void;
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
}

/**
 * The app's table: find, filter, sort, pages with their numbers, and how
 * many rows to a page. A view brings its rows and columns.
 */
export function DataTable<T>({
  id, title, description, noun, items, total = items.length, rowId, columns,
  defaultSort, searchText, searchPlaceholder, filters, filterKey = "",
  onClearFilters, actions, loading = false, empty, activeId, section = false, footer,
  plainWhenShort = false,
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
        searchText(item).toLowerCase().includes(text.trim().toLowerCase()),
    },
    pagination: { pageSize },
    sorting: sortColumn
      ? { defaultState: { sortingColumn: sortColumn, isDescending: defaultSort?.descending } }
      : {},
  });
  const [shownKey, setShownKey] = useState(filterKey);
  if (filterKey !== shownKey) {
    setShownKey(filterKey);
    collection.setCurrentPage(1);
  }
  const searching = !!filterProps.filteringText;
  const narrowed = searching || !!filterKey;
  const shown = searching ? filteredItemsCount : items.length;
  const plain = plainWhenShort && !narrowed && total <= PAGE_SIZES[0];

  return (
    <Table<T>
      {...collectionProps}
      items={page}
      columnDefinitions={columns}
      trackBy={rowId}
      variant={section ? "container" : "full-page"}
      stickyHeader={!section}
      footer={footer}
      wrapLines
      loading={loading}
      loadingText={`Loading ${noun[1]}`}
      selectedItems={page.filter((i) => rowId(i) === activeId)}
      header={(
        <Header
          variant={section ? "h2" : "h1"}
          description={description}
          counter={narrowed ? `(${shown}/${total})` : `(${total})`}
          actions={actions}
        >
          {title}
        </Header>
      )}
      filter={!plain && (
        <SpaceBetween direction="horizontal" size="xs">
          <TextFilter
            {...filterProps}
            filteringPlaceholder={searchPlaceholder}
            filteringAriaLabel={searchPlaceholder}
            countText={counted(filteredItemsCount, noun)}
          />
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
      preferences={!plain && (
        <CollectionPreferences
          title="Preferences"
          confirmLabel="Confirm"
          cancelLabel="Cancel"
          preferences={{ pageSize }}
          pageSizePreference={{
            title: "Rows per page",
            options: PAGE_SIZES.map((n) => ({ value: n, label: counted(n, noun) })),
          }}
          onConfirm={({ detail }) => {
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
  );
}
