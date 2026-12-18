# Image Delivery Patterns

Processing produces files. Delivery makes them fast: the right width, the right format, the right priority, and a cache that never goes back to the origin.

## 1. The width ladder

For most content images, generate widths `[320, 640, 960, 1280, 1600, 1920, 2560]` (drop any wider than the source; never upscale). For avatars/thumbnails add smaller steps (`64, 128, 192`). Each width exists in AVIF, WebP, and JPEG (unless alpha requires PNG/WebP). Keep the ladder in one shared constant used by the worker, the API response, and the frontend so they never disagree.

## 2. HTML `<picture>` with `srcset` and `sizes`

```html
<picture>
  <source type="image/avif"
          srcset="https://cdn.example.com/img/p1/v1/320.avif 320w,
                  https://cdn.example.com/img/p1/v1/640.avif 640w,
                  https://cdn.example.com/img/p1/v1/960.avif 960w,
                  https://cdn.example.com/img/p1/v1/1280.avif 1280w"
          sizes="(max-width: 640px) 100vw, 640px">
  <source type="image/webp"
          srcset="https://cdn.example.com/img/p1/v1/320.webp 320w,
                  https://cdn.example.com/img/p1/v1/640.webp 640w,
                  https://cdn.example.com/img/p1/v1/960.webp 960w,
                  https://cdn.example.com/img/p1/v1/1280.webp 1280w"
          sizes="(max-width: 640px) 100vw, 640px">
  <img src="https://cdn.example.com/img/p1/v1/1280.jpg"
       srcset="https://cdn.example.com/img/p1/v1/320.jpg 320w,
               https://cdn.example.com/img/p1/v1/640.jpg 640w,
               https://cdn.example.com/img/p1/v1/960.jpg 960w,
               https://cdn.example.com/img/p1/v1/1280.jpg 1280w"
       sizes="(max-width: 640px) 100vw, 640px"
       width="1280" height="853"
       alt="Product photo"
       loading="lazy" decoding="async">
</picture>
```

Why `<picture>` with `type` sources: AVIF/WebP get their own URLs (great CDN caching — no `Vary: Accept` needed), and browsers without support fall back cleanly.

### Writing `sizes` correctly

`sizes` tells the browser the rendered width **before** CSS loads, so it picks the smallest file that covers the slot at the device's pixel ratio.

| Layout | `sizes` |
|---|---|
| Full-bleed mobile / full-width hero | `100vw` |
| Content column max 720 px | `(max-width: 720px) 100vw, 720px` |
| 3-column card grid in a 1200 px container with 16 px gaps | `(max-width: 640px) 100vw, (max-width: 1024px) 50vw, 380px` |
| Sidebar thumbnail, 96 px CSS | `96px` |
| Avatar, 40 px CSS | `40px` or just use the 128 px file |

Rules:

- A `sizes` mismatch is the #1 cause of "we generate 5 sizes but everyone downloads 1600 px". Open DevTools, emulate a 390 px phone at DPR 3, and confirm the selected width is ~960–1280 px (not 2560), while a 360 px-wide slot at DPR 2 picks ~720 px.
- If `sizes` is omitted, browsers assume `100vw`.
- Always set `width`/`height` attributes (intrinsic pixels) so the browser reserves space. In CSS, `img { max-width: 100%; height: auto; }` keeps the ratio. For arbitrary containers use `aspect-ratio: 16 / 9; object-fit: cover;`.
- Don't mix `width`/`height` HTML attributes with `fill`-style absolute sizing; pick one layout approach.

### Loading priority

| Image | Attributes |
|---|---|
| LCP image (hero, first product photo above the fold) | `loading="eager" fetchpriority="high"` — never lazy. Optionally `<link rel="preload" as="image" imagesrcset=... imagesizes=...>` (one image only) |
| Other above-the-fold images | default (`loading="eager"` or omit `loading`); don't set `fetchpriority="high"` on them |
| Below the fold, carousels, grids | `loading="lazy" decoding="async"` |
| Decorative | `alt=""`, lazy if below fold |

Do not lazy-load everything (it delays LCP), and do not preload everything (it competes with the LCP request). One `fetchpriority="high"` per page.

### React helper

```tsx
const WIDTHS = [320, 640, 960, 1280, 1600, 1920, 2560];

export function ResponsiveImage({
  baseUrl, width, height, alt, widths = WIDTHS, sizes, className,
  priority = false, ext = "jpg",
}: {
  baseUrl: string;             // https://cdn.example.com/img/p1/v1
  width: number; height: number; alt: string;
  widths?: number[]; sizes?: string; className?: string;
  priority?: boolean; ext?: "jpg" | "webp" | "avif";
}) {
  const available = widths.filter((w) => w <= width);
  const list = available.length ? available : [width];
  const srcSet = (e: string) => list.map((w) => `${baseUrl}/${w}.${e} ${w}w`).join(", ");
  const largest = list[list.length - 1];
  return (
    <picture>
      {ext === "jpg" && <source type="image/avif" srcSet={srcSet("avif")} sizes={sizes} />}
      {ext === "jpg" && <source type="image/webp" srcSet={srcSet("webp")} sizes={sizes} />}
      <img
        src={`${baseUrl}/${largest}.${ext}`}
        srcSet={srcSet(ext)} sizes={sizes}
        width={width} height={height} alt={alt} className={className}
        loading={priority ? "eager" : "lazy"}
        fetchPriority={priority ? "high" : "auto"}
        decoding="async"
      />
    </picture>
  );
}
```

`ext` is the fallback format (the `<picture>` sources supply AVIF/WebP when the fallback is JPEG). If the image has transparency and only WebP/AVIF/PNG variants were generated, pass `ext="webp"` (or adapt the helper).

## 3. Next.js `next/image` (Next.js 16)

```tsx
import Image from "next/image";

// LCP hero: preload + high fetch priority
<Image
  src="https://cdn.example.com/img/p1/v1/1920.jpg"
  alt="..."
  width={1920} height={1280}
  sizes="100vw"
  preload
  fetchPriority="high"
/>

// Card in a responsive grid
<Image
  src="https://cdn.example.com/img/p1/v1/1920.jpg"
  alt="..."
  width={640} height={427}
  sizes="(max-width: 640px) 100vw, (max-width: 1024px) 50vw, 380px"
/>

// Fixed fill container (needs a positioned parent + sizes)
<div style={{ position: "relative", aspectRatio: "16 / 9" }}>
  <Image src={url} alt="" fill sizes="(max-width: 768px) 100vw, 33vw" style={{ objectFit: "cover" }} />
</div>
```

- **Next.js 16 changes:** `priority` is deprecated; use `preload` for the LCP image (adds a preload hint) and/or `loading="eager"`. `preload` alone doesn't set fetch priority — combine with `fetchPriority="high"`.
- Configure `images.qualities` (default `[75]`) and pass `quality={75}` only with values from that list. `images.formats: ["image/avif", "image/webp"]` enables AVIF (the default is WebP only; AVIF encoding is slower on first request).
- `images.remotePatterns` must allow your CDN host + path; `images.minimumCacheTTL` defaults to 4 hours (Next 16). For immutable CDN images, set a longer `minimumCacheTTL`, or skip the built-in optimizer with a custom `loaderFile` that points directly at your CDN variants.
- **If your CDN already transforms images** (Cloudinary, imgix, Supabase render, etc.), use the provider's loader (`loader` prop or `loaderFile`) instead of double-optimizing. Your loader receives `{ src, width, quality }` and returns the CDN URL.
- **Blur placeholder:** for remote images provide your own `placeholder="blur" blurDataURL={tinyBase64}` (from the worker's ThumbHash/BlurHash or a 16 px JPEG). Static imports get it automatically.
- **SVG/GIF:** use `unoptimized` (automatic for `.svg` srcs) — don't enable `dangerouslyAllowSVG`.
- **Shared helper pattern:** if you build `srcset` yourself, `getImageProps()` returns the props for an `<img>`/`<picture>` (useful for art direction with `<picture><source media=...>`).

## 4. React Native / Expo

`expo-image` is the default choice (caching, blurhash placeholders, transitions, GIF/AVIF/WebP support):

```tsx
import { Image } from "expo-image";

const BLURHASH = "L6Pj0^i_.AyE_3t7t7R**0o#DgR4"; // from the API/worker

export function PostPhoto({ photo, displayWidth }: { photo: Photo; displayWidth: number }) {
  // Request the derivative nearest to the rendered width × screen density.
  const target = pickWidth(photo.widths, displayWidth * PixelRatio.get());
  return (
    <Image
      source={{ uri: photo.urls[target] }}       // API gives per-width URLs or a builder
      placeholder={{ blurhash: photo.placeholder ?? BLURHASH }}
      contentFit="cover"
      transition={150}
      cachePolicy="memory-disk"
      priority={photo.isHero ? "high" : "normal"}
      style={{ width: displayWidth, aspectRatio: photo.width / photo.height, borderRadius: 12 }}
      accessibilityLabel={photo.alt}
    />
  );
}

function pickWidth(widths: number[], needed: number) {
  return widths.find((w) => w >= needed) ?? widths[widths.length - 1];
}
```

- There is no `srcset` in React Native: **you** pick the width. Use the measured container width × `PixelRatio.get()` and round up to the ladder. A 48 px avatar at DPR 3 needs the nearest step ≥ 144 px, not 1920 px.
- If using a provider with URL transforms (Cloudinary, imgix, ImageKit, Images), build a per-size URL such as `?w=${target}&q=auto&f=auto` or `c_limit,w_${target},f_auto,q_auto`; on the server, avoid returning 8 signed URLs per image if you can sign the single needed URL on demand (signed URLs are per-URL; returning a small map of widths is usually simplest).
- `cachePolicy="memory-disk"` caches on device. Because keys are immutable, no cache-busting is needed; a changed image gets a new key.
- In lists (`FlashList`/`FlatList`), set `recyclingKey={item.id}` on `expo-image` (or `recyclingKey` prop) so recycled cells don't flash the previous image. Give every image a fixed `aspectRatio`/height so the list doesn't jump while loading.
- `placeholder` accepts a `blurhash` or `thumbhash` string (no base64 prefix). `transition` is a subtle fade; keep it short (100–200 ms).
- For plain `react-native` Image or `react-native-fast-image`: same sizing logic; enable disk caching and use the provider's CDN URL. `Image.getSize` is not needed — the API already returns `width`/`height`.
- Don't put full-resolution camera images in the JS bundle or send base64 over the bridge; upload to storage and render the CDN URL.

## 5. Cache headers and CDN behavior

| Resource | `Cache-Control` | Notes |
|---|---|---|
| Hashed/versioned derivative (`/img/p1/v1/640.webp`) | `public, max-age=31536000, immutable` | Never overwrite the file. One year cache is safe |
| Non-versioned public image (can't change the key) | `public, max-age=3600, stale-while-revalidate=86400` | Accept that updates take up to an hour; prefer versioning |
| Private/authenticated media | `private, no-store` on API metadata; signed CDN URLs with short expiry | Never put `public` caching on shared caches for private data; signed URLs are uncacheable by shared caches unless scoped |
| Original uploads bucket | `private` bucket policy (no public cache) | Not served to clients |
| API list responses with image URLs | App's normal API cache rules (usually `private, no-store` for authenticated) | URLs are data, not the bytes |

- **Same URL negotiating format** (e.g., Cloudinary `f_auto`, imgix `auto=format`, Cloudflare `format=auto`): the CDN must include `Accept` in its cache key (usually `Vary: Accept` or provider-managed). With separate `.avif`/`.webp`/`.jpg` URLs you avoid this entirely and get the best hit rate. Do not set `Vary: *`.
- **CDN cache key hygiene:** strip cookies and irrelevant query parameters at the CDN (CloudFront cache policy with no cookies and no forwarded query strings beyond needed ones; Cloudflare Cache Rules ignoring tracking params). Signed URLs with `exp`/`sig`/`token` params are per-request; let the provider handle their cache key (or cache at the browser with `private`).
- **Serve correct `Content-Type`**: `image/avif`, `image/webp`, `image/jpeg`, `image/png`. Many CDNs derive it from the file extension; verify with `curl -sI`. Wrong type + `X-Content-Type-Options: nosniff` = broken images or downloads.
- **CORS:** if images are drawn to `<canvas>`, fetched, or used as WebGL textures, the CDN needs `Access-Control-Allow-Origin` for your app origins (and `crossorigin="anonymous"` on the element).
- **Compression:** CDNs gzip/brotli text; images are already compressed, so don't expect CDN "compression" settings to shrink JPEGs/WebPs. Don't double-compress by wrapping images in gzip.
- **HTTP/2 or HTTP/3 + TLS** on the CDN hostname; serve from a custom domain on your own DNS if possible (cookies/third-party restrictions, reputation).
- **Hotlink protection:** public image URLs are public. If bandwidth abuse matters, use signed URLs/cookies via CloudFront/Cloudflare or limit transformations (Cloudinary strict transformations, Cloudflare Images named variants only) rather than brittle Referer checks.
- **Invalidations:** avoid them. Changing the key is instant and free; invalidation is slow and sometimes billed.

### Verifying with curl

```bash
curl -sI https://cdn.example.com/img/p1/v1/640.avif
# HTTP/2 200
# content-type: image/avif
# cache-control: public, max-age=31536000, immutable
# (then request again; look for age > 0 and x-cache / cf-cache-status: HIT)

curl -sI https://cdn.example.com/img/p1/v1/640.jpg -H "Accept: image/avif,image/webp,*/*"  # same URL variant checks if negotiating

# Private check: must NOT be publicly readable
curl -sI https://private-bucket.s3.amazonaws.com/originals/t1/p1/original   # expect 403
curl -sI https://public-bucket.s3.amazonaws.com/img/p1/v1/640.jpg           # expect 403 (only via CDN/OAC)
```

## 6. Special surfaces

- **Open Graph / Twitter cards:** absolute CDN URLs, ~1200 × 630 JPG or PNG (some crawlers don't handle AVIF/WebP), no lazy loading, no signed URLs that expire before a crawler fetches them. Generate one dedicated OG derivative per shareable page.
- **Email:** absolute URLs, JPEG/PNG (email clients widely lack WebP/AVIF support), explicit `width`/`height` attributes, no `srcset` (inconsistent client support). Email opens are authentication-free — use public or long-lived signed URLs deliberately.
- **PDFs/exports:** fetch derivatives server-side with explicit dimensions; don't embed originals.
- **Dynamic/transient images** (maps, charts, QR codes): set a short TTL or version key; don't mark `immutable`.
- **Placeholder/LQIP:** store blurhash/thumbhash or a 16–24 px base64 thumbnail with the image row; show it as background/placeholder while the real image loads.

## 7. Delivery checklist

- [ ] Width ladder generated and stored in one place; no upscaling.
- [ ] `<picture>`/provider transform picks AVIF/WebP with JPEG fallback; correct `Content-Type`.
- [ ] `sizes` matches layout; mobile emulation downloads a small derivative.
- [ ] `width`/`height` or `aspect-ratio` on every image; no layout shift.
- [ ] LCP image eager + high priority (Next 16: `preload` + `fetchPriority`), everything else lazy.
- [ ] Immutable cache headers verified on a cached hit (`age`/`x-cache`/`cf-cache-status`); CDN cache key clean.
- [ ] Private media inaccessible without a valid short-lived signed URL.
- [ ] React Native: per-component width selection, `cachePolicy`, `placeholder`, `recyclingKey` in lists, explicit aspect ratio.
- [ ] OG/email surfaces use compatible formats (JPEG/PNG) and absolute durable URLs.
