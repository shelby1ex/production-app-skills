# Client Pagination Patterns

The server contract (see `references/sql-recipes.md`) is `data` + `pageInfo: { nextCursor, prevCursor, hasMore }`, or for bounded admin tables `data` + `page: { limit, offset, total, totalCapped }`. This file covers consuming that contract without duplicate rows, stale responses, or inaccessible controls.

## 1. Shared client helpers

```ts
export type Page<T> = {
  data: T[];
  pageInfo: { nextCursor: string | null; prevCursor?: string | null; hasMore: boolean };
};

export async function fetchPage<T>(
  url: string,
  params: Record<string, string | number | undefined | null>,
  signal?: AbortSignal,
): Promise<Page<T>> {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
  }
  const res = await fetch(`${url}?${qs}`, { signal, headers: { Accept: "application/json" } });
  if (!res.ok) throw new Error(await res.text().catch(() => res.statusText));
  return res.json();
}

/** Dedupe across pages and optimistic updates by id, keeping the newest copy. */
export function dedupeById<T extends { id: string }>(items: T[]): T[] {
  const seen = new Map<string, T>();
  for (const item of items) seen.set(item.id, item);
  return [...seen.values()];
}
```

- Never build query strings by concatenating filter text; `URLSearchParams` handles encoding (including the base64url cursor's `-`/`_`, which are safe anyway).
- Always pass the caller's `AbortSignal` so navigation or filter changes cancel in-flight pages.
- Keep the cursor as an opaque string. The client must not decode or construct cursors.

## 2. TanStack Query v5 — infinite scroll

TanStack Query v5 requires `initialPageParam`, and `getNextPageParam` returns `undefined` when there is no next page.

```tsx
import { useInfiniteQuery } from "@tanstack/react-query";

export function usePostFeed(filters: { status?: string; tag?: string }) {
  return useInfiniteQuery({
    queryKey: ["posts", "feed", filters],        // filters reset the cache automatically
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) =>
      fetchPage<Post>("/api/posts", { limit: 20, cursor: pageParam, ...filters }, signal),
    getNextPageParam: (lastPage) =>
      lastPage.pageInfo.hasMore ? lastPage.pageInfo.nextCursor : undefined,
    staleTime: 30_000,
  });
}
```

Rendering:

```tsx
function Feed({ filters }: { filters: { status?: string; tag?: string } }) {
  const {
    data, error, isPending, isFetchingNextPage, hasNextPage, fetchNextPage, refetch,
  } = usePostFeed(filters);

  if (isPending) return <FeedSkeleton />;
  if (error && !data) return <FeedError onRetry={refetch} />;

  const items = dedupeById(data.pages.flatMap((p) => p.data));

  return (
    <div>
      <ul>
        {items.map((post) => <PostCard key={post.id} post={post} />)}
      </ul>
      {error && <p role="alert">Couldn't load more. <button onClick={() => refetch()}>Retry</button></p>}
      <LoadMore
        hasNextPage={hasNextPage}
        loading={isFetchingNextPage}
        onLoadMore={() => fetchNextPage()}
      />
    </div>
  );
}
```

Rules:

- `queryKey` must include every filter and sort that affects the result. Changing a filter creates a fresh cache entry and starts at page 1 automatically. If you keep a manual `cursor` in component state, reset it when filters change.
- Do **not** put the cursor in the query key for `useInfiniteQuery`; the cursor is `pageParam`, not part of the key. (For a manual "load more with `useQuery`", it is a key component.)
- Deduplicate by `id` before rendering. Real-time inserts, refetches, and retries can produce the same row in two pages; React will warn about duplicate keys and show double rows otherwise.
- `fetchNextPage()` is idempotent while a page is in flight in TanStack Query, but guard your own scroll triggers with `hasNextPage && !isFetchingNextPage`.
- If data changes while paging and you want fresh first pages, call `refetch()` on focus/reconnect (default) and dedupe.
- Next.js 15+ caution: if you use `useInfiniteQuery`, the component must be a Client Component (`"use client"`); fetch the first page on the server and hydrate it with `HydrationBoundary` if SSR matters.
- Retry policy: do not auto-retry a `400` (bad cursor). Prefer `retry: (count, err) => count < 2 && !isClientError(err)`.

### Invalidation after mutations

After creating/deleting a post, invalidate the feed (`queryClient.invalidateQueries({ queryKey: ["posts"] })`) or optimistically update every cached infinite page. Do not splice by index; splice by id:

```ts
queryClient.setQueryData<InfiniteData<Page<Post>>>(feedKey, (old) =>
  old && {
    ...old,
    pages: old.pages.map((p) => ({
      ...p,
      data: p.data.filter((x) => x.id !== deletedId),
    })),
  },
);
```

## 3. Load-more without a query library

If the app does not use TanStack Query:

```tsx
function useLoadMore<T extends { id: string }>(endpoint: string, params: URLSearchParams) {
  const [items, setItems] = useState<T[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(true);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  const controllerRef = useRef<AbortController | null>(null);
  const requestId = useRef(0);

  // New filter set: start over and abort whatever is in flight.
  useEffect(() => {
    controllerRef.current?.abort();
    requestId.current += 1;
    setItems([]); setCursor(null); setHasMore(true); setError(null);
  }, [params.toString()]);

  const load = useCallback(async () => {
    if (loading || !hasMore) return;
    const id = ++requestId.current;
    controllerRef.current?.abort();
    const ac = new AbortController();
    controllerRef.current = ac;
    setLoading(true); setError(null);
    try {
      const page = await fetchPage<T>(endpoint, {
        ...Object.fromEntries(params), cursor, limit: 20,
      }, ac.signal);
      if (id !== requestId.current) return; // stale response, discard
      setItems((prev) => dedupeById([...prev, ...page.data]));
      setCursor(page.pageInfo.nextCursor);
      setHasMore(page.pageInfo.hasMore && !!page.pageInfo.nextCursor);
    } catch (e) {
      if (ac.signal.aborted) return;
      setError(e as Error);
    } finally {
      if (id === requestId.current) setLoading(false);
    }
  }, [endpoint, params, cursor, hasMore, loading]);

  return { items, hasMore, loading, error, load, reload: () => { /* reset state, call load */ } };
}
```

The two guards that matter: abort in-flight requests when params change, and compare a monotonically increasing request id before applying a response.

## 4. Next.js App Router — state in the URL

For shareable/back-button-safe pagination, keep filters and cursor (feed) or page (admin) in the URL. Search params are the source of truth; the component derives requests from them.

```tsx
// app/posts/page.tsx (Server Component)
import { PostList } from "./post-list";

export default async function PostsPage({
  searchParams,
}: {
  searchParams: Promise<{ cursor?: string; status?: string }>; // Next.js 15+: searchParams is a Promise
}) {
  const { cursor, status } = await searchParams;
  return <PostList cursor={cursor ?? null} status={status} />;
}
```

```tsx
// app/posts/post-list.tsx
"use client";
import { useRouter, useSearchParams } from "next/navigation";
import { useTransition } from "react";

export function PostList({ cursor, status }: { cursor: string | null; status?: string }) {
  const router = useRouter();
  const params = useSearchParams();
  const [pending, startTransition] = useTransition();

  function go(nextCursor: string | null) {
    const next = new URLSearchParams(params);
    if (nextCursor) next.set("cursor", nextCursor); else next.delete("cursor");
    startTransition(() => router.push(`/posts?${next}`, { scroll: false }));
  }
  // ... render posts + Next button calling go(pageInfo.nextCursor)
}
```

- Use `router.push` for page/cursor changes so the back button walks pages; use `router.replace` for filter edits that should not pollute history.
- Reset the cursor when filters change: delete `cursor` from the params, set the new filter, push or replace. Also reset scroll position for a filter change, but not when loading the next page of an infinite feed.
- `scroll: false` keeps position when appending to a feed; for numbered admin tables, scroll to top after a page change.
- Use `useTransition` / `pending` for the pending UI instead of blocking navigation.
- For infinite scroll with Server Components, the simplest correct pattern is a Client Component feed that receives the first page from the server as `initialData` and uses `useInfiniteQuery` with `initialData: { pages: [firstPage], pageParams: [null] }`.
- `useSearchParams()` is a Client Component hook; Server Components read the `searchParams` prop instead (a Promise in Next.js 15+, so `await` it). Do not try to make a cursor-paginated list statically cached at page 1 — keyed/dynamic rendering is the point of URL-driven pagination.

## 5. Numbered admin pagination (offset)

```tsx
"use client";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { usePathname, useRouter, useSearchParams } from "next/navigation";

export function UsersTable() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const page = Math.max(1, Number(params.get("page") ?? "1") || 1);
  const limit = 25;

  const { data, isFetching, isPlaceholderData, error } = useQuery({
    queryKey: ["admin", "users", { page, limit }],
    queryFn: ({ signal }) => fetchPage<User>("/api/admin/users", { page, limit }, signal),
    placeholderData: keepPreviousData,      // v5 replacement for keepPreviousData: true
    staleTime: 10_000,
  });

  function setPage(p: number) {
    const next = new URLSearchParams(params);
    next.set("page", String(p));
    router.push(`${pathname}?${next}`, { scroll: true });
  }

  if (error) return <p role="alert">Failed to load users.</p>;
  const total = data?.page.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / limit));

  return (
    <section aria-busy={isFetching}>
      <table aria-label="Users"> {/* rows from data.data, dimmed when isPlaceholderData */} </table>
      <nav aria-label="Pagination">
        <button onClick={() => setPage(page - 1)} disabled={page <= 1}>Previous</button>
        <span>Page {page} of {page >= 3 ? `~${pages}` : pages}{data?.page.totalCapped ? "+" : ""}</span>
        <button onClick={() => setPage(page + 1)} disabled={page >= pages || data?.page.totalCapped}>Next</button>
      </nav>
    </section>
  );
}
```

- `keepPreviousData` (v5: `placeholderData: keepPreviousData`) prevents layout jumps while the next page loads; dim the table and set `aria-busy`.
- Any filter change must set `page` back to 1 in the same URL update.
- Show the true total only when it is exact (`totalCapped === false`); otherwise show "10,000+" and disable jumping beyond the cap.
- Persist `page`, filters, and sort in the URL so refresh/share/back works.
- For very large admin tables, prefer cursor "next/previous" over page numbers, and say why in the UI ("Newest first") rather than showing fake page counts.

## 6. React Native / Expo

Use the same TanStack Query `useInfiniteQuery` hook above. For the list itself prefer `FlashList` (Shopify, supported in Expo) or `FlatList`; both virtualize.

```tsx
import { FlashList } from "@shopify/flash-list";

export function PostFeed() {
  const q = usePostFeed({});
  const items = useMemo(
    () => dedupeById(q.data?.pages.flatMap((p) => p.data) ?? []),
    [q.data],
  );

  return (
    <FlashList
      data={items}
      keyExtractor={(item) => item.id}
      renderItem={({ item }) => <PostCard post={item} />}
      onEndReachedThreshold={0.5}
      onEndReached={() => {
        if (q.hasNextPage && !q.isFetchingNextPage) void q.fetchNextPage();
      }}
      ListFooterComponent={
        q.isFetchingNextPage ? <ActivityIndicator /> : q.hasNextPage ? null : <ListEnd />
      }
      refreshing={q.isRefetching && !q.isFetchingNextPage}
      onRefresh={() => void q.refetch()}
      ListEmptyComponent={q.isPending ? <FeedSkeleton /> : <EmptyState />}
    />
  );
}
```

- `FlatList` equivalents: `onEndReached`, `onEndReachedThreshold={0.5}`, `ListFooterComponent`, `refreshing`/`onRefresh`, `keyExtractor={(item) => item.id}`. `FlatList` needs `getItemLayout` only if rows have a fixed height and you measure jank; otherwise leave it out.
- Guard `onEndReached` against firing repeatedly: call only when `hasNextPage && !isFetchingNextPage`. `FlatList` can fire on mount or after a short list; with the guard it is harmless.
- Pull-to-refresh should refetch **all** loaded pages or reset to page 1. Resetting is cheaper: `queryClient.resetQueries({ queryKey })` or refetch; choose one and avoid leaving stale page 5 after a refresh of pages 1–4.
- Chat / prepend lists: fetch older messages with `fetchNextPage` (cursor goes backward in time), then use `maintainVisibleContentPosition` (FlashList) or the `inverted` FlatList pattern so the viewport doesn't jump. A cursor for newer messages is separate state.
- Keep screen-reader hints: `accessibilityLabel` on the list ("Posts, loading more"), and announce end-of-list or errors via `AccessibilityInfo.announceForAccessibility`.
- Cursor state does not belong in global navigation params for feeds; keep it in query cache keyed by filters so navigating back restores already-loaded pages (`staleTime`), while pull-to-refresh updates.

## 7. Race conditions and stale responses

| Symptom | Cause | Fix |
|---|---|---|
| List flickers between old filter's results and new filter's | Two requests in flight, slower one resolves last | `AbortSignal` + request id guard, or put params in query key so results are cached per param set |
| Duplicate rows after "load more" | Same row returned by adjacent pages, or double `fetchNextPage` | Dedupe by id in render; guard on `isFetchingNextPage` |
| First page resets when navigating back | State lives only in component memory; refetch on mount with stale filter | URL state (admin) or query cache with `staleTime` (feeds) |
| Next page uses the old cursor after filters changed | Cursor state not reset with filters | Derive requests from URL/filter params; cursor only from last response |
| Infinite loop of requests at the bottom | `onEndReached` fires, list still short, fires again | Guard with `hasNextPage && !isFetchingNextPage`; show a footer spinner (it changes layout and stops the loop) |
| Retry storms on a bad cursor | Auto-retry on 4xx | Don't retry 4xx; reset to page 1 and refetch |

## 8. Accessibility checklist

- Use a real `<button>` for "Load more" when not using automatic infinite scroll, or as a fallback after a few auto-loads. Scrolling must never be the only way to get more content — keyboard and screen-reader users need a control in the tab order.
- After appending items, don't move focus. If the user activated "Load more", keep focus on the button (or the first new item's heading if the list is short) and announce "20 more posts loaded" via an `aria-live="polite"` status region.
- Set `aria-busy="true"` on the list while loading and render a visible loading indicator; avoid removing existing items during a load.
- Numbered pagination: wrap in `<nav aria-label="Pagination">`, mark current page with `aria-current="page"`, and after changing pages move focus to the table/list heading, then scroll to top.
- Show errors next to the control that failed with a retry button, not only a toast.
- Images in list rows must have explicit dimensions (or aspect ratios) so appending pages doesn't shift layout — see the `image-cdn` skill.
