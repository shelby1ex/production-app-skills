---
name: image-cdn
description: "Build or fix the image pipeline for any app: validate uploads, re-encode and strip EXIF/GPS, generate responsive AVIF/WebP/JPEG variants, store originals privately under immutable versioned keys, and deliver through a CDN with signed URLs for private media. Covers sharp processing, S3/R2/Supabase/Cloudinary/imgix/Cloudflare Images/ImageKit recipes, Next.js next/image, HTML srcset, and React Native/Expo. Use when adding image uploads, avatars, galleries, product photos, or fixing slow, huge, unoptimized, or public bucket images."
---

# Image CDN

Photos are the heaviest and most sensitive thing most apps store. A production media path has four parts: **validate** what comes in, **re-encode** it server-side, **store** originals privately and derivatives under immutable keys, and **deliver** compressed modern formats through a CDN with correct cache headers. Never serve raw user uploads from the app server or a public bucket.

## Core rules

1. **Never trust the client.** Validate content type by magic bytes (not MIME header or extension), enforce a file-size cap at the proxy/storage policy **and** in the app, cap decoded dimensions/pixel count before decoding, and rate-limit uploads. Reject SVG from untrusted users (or sanitize and serve with `Content-Disposition: attachment` + CSP); treat animated GIF/HEIC deliberately.
2. **Decode once, derive many.** One worker decodes the original, auto-orients it from EXIF, strips all metadata, and writes every derivative (widths × formats) from that orientation-corrected master. Do not repeatedly decode and re-encode derivatives from each other (generation loss).
3. **Strip metadata (EXIF/GPS/XMP/IPTC) from every public derivative.** `.rotate()` applies EXIF orientation; sharp's default output removes metadata. Never call `.withMetadata()` / `.keepExif()` / `.keepMetadata()` on public outputs. Keep the original's metadata only inside the private original store if the product needs it (for example photographer attribution).
4. **Immutable, content-versioned keys.** `uploads/{ownerId}/{imageId}/{version}/{width}.{ext}` or content-addressed `img/{sha256}/{width}.{ext}`. Never overwrite an existing derivative; a changed image gets a new `imageId`/`version`. This is what makes `Cache-Control: public, max-age=31536000, immutable` safe and lets you keep one CDN URL per variant for a year.
5. **Originals are private; derivatives are CDN-served.** Original uploads live in a private bucket/container accessible only to the worker (and authorized admins). Public derivatives go in the CDN-backed public store. Private derivatives (documents, paid content, DM attachments) must be served via signed, expiring URLs or an authenticated proxy — never a public URL or a predictable unauthenticated key.
6. **Every image is served at the size it is displayed.** Generate a width ladder (for example 320, 640, 960, 1280, 1600, 1920, 2560) with no upscaling, and let the browser choose with `srcset`/`sizes` (or `next/image`, or the provider's auto-format/auto-quality URL). Do not ship 4000 px JPEGs into 320 px cards.
7. **Modern formats with fallbacks.** AVIF and WebP first, JPEG fallback (PNG only for images that need lossless/alpha at small sizes). Use content negotiation or separate variant URLs. Tune quality per format (start AVIF 50–60, WebP 75–80, JPEG 78–82) and check visually.
8. **Reserve the space.** Every rendered image has explicit `width`/`height` or a CSS aspect ratio to prevent layout shift. Lazy-load everything below the fold (`loading="lazy" decoding="async"`); preload/eager-load only the actual LCP image (`fetchpriority="high"`), not every image on the page.
9. **CDN or it doesn't count.** Assets are served from a CDN hostname (or the provider's image CDN), with cache headers verified by `curl -I` and an `age`/cache-status header showing hits. App servers never proxy original image bytes on every request.
10. **Prefer what already exists.** If the project already uses Supabase, S3, Cloudinary, Cloudflare, Vercel, or imgix, use that provider's image features instead of adding a second vendor or a new account. Adding a paid service requires asking.

## The pipeline

```
client ──1. request upload slot──▶ server (auth, rate limit, validate declared type/size, create imageId)
       ◀─2. presigned PUT/POST──── server (or accept multipart for small apps)
       ──3. upload original──────▶ PRIVATE store (originals/{owner}/{imageId}/original)
                                        │
                          queue/worker ──┴─▶ decode → auto-orient → strip metadata
                                             → variants (widths × avif/webp/jpeg)
                                             → PUBLIC/CDN store (immutable keys) + DB row (status, variants)
client ──4. fetch metadata/URLs──▶ API returns derivative URLs (or base URL + dimensions)
       ──5. load image───────────▶ CDN → public store (cache hit)
```

- Small apps can upload through the server route (`multipart/form-data` → validate → process synchronously if under a few seconds → respond with URLs). Move processing to a queue/worker as soon as uploads are large or bursty; return `202` with a placeholder/pending state.
- Direct-to-storage uploads (presigned `PUT` or `POST` policy) avoid running image bytes through the app server. Constraints (content-length range, content-type allowlist, key prefix, expiry) belong in the signature. The worker must still magic-byte-sniff and re-encode; never trust the declared type.
- Store a DB row per image: id, owner/tenant, original key, status (`pending`/`ready`/`failed`), width, height, blurhash/dominant color optional, variant keys or base key, created_at, version. Deleting an image deletes DB row + objects (or marks deleted and schedules purge).
- For private media: serve short-lived signed URLs (CloudFront signed URL/cookies, Cloudflare Images signed URLs, Supabase `createSignedUrl`, Cloudinary `type: authenticated`/private, S3 presigned GET) or a CDN with signed cookies. Keep TTLs minutes-to-hours; never put a long-lived signed URL in a public cache.

## What to change in an existing app

1. **Find the media surfaces.** Grep for `<img`, `next/image`, `<Image`, `ImageBackground`, `FastImage`, `expo-image`, `blob:`/`URL.createObjectURL`, `input type="file"`, `accept="image/`, `multer`, `formData`, `upload`, `getPublicUrl`, `createSignedUrl`, `putObject`, `storage.from`, `avatarUrl`, `coverUrl`, `photo`, bucket names, CDN hostnames.
2. **Find the weak links.** Public buckets; originals served directly; no file-size/dimension limits; client-only validation; MIME-type trust; no EXIF stripping (check by downloading a sample derivative and inspecting metadata); full-size originals in list endpoints; `<img src={hugeUrl}>` with no `srcset`/dimensions/lazy loading; app server streaming files (`sendFile`, `res.download`, `/uploads/*` static dir); no cache headers or `no-cache` on immutable assets; images stored as base64 data URLs in the database.
3. **Fix upload security first**, then processing, then delivery. A pretty CDN in front of an unvalidated upload endpoint is still an outage waiting to happen.
4. **Migrate existing originals without breaking URLs** if they are already indexed/shared: keep old URLs working via redirect to the new CDN derivative, or backfill derivatives and switch when ready. New immutable keys for all new content.
5. **Check quotas and costs before bulk reprocessing.** Backfills of 100k images cost CPU/time and CDN/provider transformation credits. Throttle workers, batch by tenant, and report the plan.

## Provider choice (quick guide)

| Existing stack | Use | Notes |
|---|---|---|
| Any, no provider yet, small team | Managed image CDN (Cloudinary, imgix, ImageKit, Cloudflare Images) | Fastest to production; URL-based transforms; check free tier and egress pricing |
| AWS | S3 (private originals + public derivatives) + CloudFront (OAC) | You run resizing yourself (sharp in a worker/Lambda); CloudFront only caches |
| Cloudflare | R2 + Cloudflare Images / Image Resizing; presigned uploads via Worker | R2 has zero egress; Images bills per stored image + transformations |
| Supabase | Storage buckets + Image Transformations (plan-dependent) + signed URLs | Private bucket + RLS policies on `storage.objects` |
| Next.js only, few images | `next/image` with a configured loader | Not a CDN by itself on self-hosted; fine on Vercel or with a custom `loaderFile` |
| React Native | Provider CDN URL with width/quality params + `expo-image` | No `srcset`; request exact size per component |

Provider-specific recipes, URL parameters, and signing details: `references/providers.md`.

## Processing recipe

The full worker is in `references/processing-pipeline.md`. The core with sharp:

```ts
import sharp from "sharp";

const WIDTHS = [320, 640, 960, 1280, 1600, 1920, 2560];
const ALLOWED = new Set(["jpeg", "png", "webp", "avif"]);

export async function processImage(input: Buffer, baseKey: string) {
  const meta = await sharp(input, { limitInputPixels: 50_000_000, failOn: "error" }).metadata();
  if (!meta.format || !ALLOWED.has(meta.format)) throw new Error("Unsupported image type");
  const srcW = meta.autoOrient?.width ?? meta.width ?? 0;
  const srcH = meta.autoOrient?.height ?? meta.height ?? 0;
  if (!srcW || !srcH) throw new Error("Missing dimensions");

  // Decode once into an orientation-corrected, metadata-free master.
  const master = await sharp(input, { limitInputPixels: 50_000_000, failOn: "error" })
    .rotate()                       // apply EXIF orientation; output carries no EXIF
    .toColorspace("srgb")
    .png({ compressionLevel: 6 })   // lossless working master; or raw buffer
    .toBuffer();

  const widths = WIDTHS.filter((w) => w <= srcW).concat(srcW < 320 ? [srcW] : []);
  const outputs: { key: string; body: Buffer; contentType: string }[] = [];

  for (const w of widths) {
    const resized = sharp(master).resize({ width: w, withoutEnlargement: true });
    const [avif, webp, jpeg] = await Promise.all([
      resized.clone().avif({ quality: 52, effort: 4 }).toBuffer(),
      resized.clone().webp({ quality: 78, effort: 4 }).toBuffer(),
      resized.clone().flatten({ background: "#ffffff" }).jpeg({ quality: 80, mozjpeg: true }).toBuffer(),
    ]);
    outputs.push(
      { key: `${baseKey}/${w}.avif`, body: avif, contentType: "image/avif" },
      { key: `${baseKey}/${w}.webp`, body: webp, contentType: "image/webp" },
      { key: `${baseKey}/${w}.jpg`,  body: jpeg, contentType: "image/jpeg" },
    );
  }
  return { width: srcW, height: srcH, outputs };
}
```

- `limitInputPixels` guards against decompression bombs; `failOn: "error"` rejects truncated/corrupt inputs.
- `resized.clone()` is required because sharp pipelines are single-use; do not reuse the same `resized` instance concurrently.
- JPEG has no alpha: `.flatten()` transparent PNGs onto a background instead of letting them turn black. If the product needs transparency, keep PNG/WebP/AVIF variants for those images.
- `toColorspace("srgb")` normalizes wide-gamut phone photos (Display P3) so colors don't shift on other displays.
- Content-addressing the base key (`img/{sha256}/...`) makes processing idempotent and dedupes identical uploads; include the owning image id in the DB row, not necessarily the key, if dedupe across tenants is acceptable. If not, key by `{ownerScope}/{imageId}/{version}`.

## Delivery recipe

```html
<picture>
  <source
    type="image/avif"
    srcset="https://cdn.example.com/img/abc123/640.avif 640w,
            https://cdn.example.com/img/abc123/1280.avif 1280w"
    sizes="(max-width: 640px) 100vw, 640px">
  <source
    type="image/webp"
    srcset="https://cdn.example.com/img/abc123/640.webp 640w,
            https://cdn.example.com/img/abc123/1280.webp 1280w"
    sizes="(max-width: 640px) 100vw, 640px">
  <img
    src="https://cdn.example.com/img/abc123/1280.jpg"
    srcset="https://cdn.example.com/img/abc123/640.jpg 640w,
            https://cdn.example.com/img/abc123/1280.jpg 1280w"
    sizes="(max-width: 640px) 100vw, 640px"
    width="1280" height="853" alt="Description"
    loading="lazy" decoding="async">
</picture>
```

- `sizes` must reflect real layout CSS. Without it the browser assumes `100vw` and downloads oversized files.
- A hero/LCP image: `loading="eager" fetchpriority="high"` (and `preload` in Next.js 16+), never lazy. In Next.js 16, `priority` is deprecated — use `preload` for preloading the LCP image, and `loading="eager"` only to disable lazy loading. See `references/delivery-patterns.md`.
- On the CDN: `Cache-Control: public, max-age=31536000, immutable` for versioned keys; ensure the CDN forwards `Accept` if it negotiates AVIF/WebP at the same URL, or use distinct `.avif`/`.webp`/`.jpg` URLs (simpler caching; recommended). Full header recipes in `references/delivery-patterns.md`.

## Verification (do these, don't assume)

- **Upload a GPS-tagged phone photo.** Download the derivative (all formats, all widths). Confirm it is rotated upright and `exiftool`/`sharp.metadata()` shows no EXIF/GPS/XMP. Confirm the original in the private bucket is not publicly reachable (`curl` → 403/404).
- **Upload abuse cases:** a `.jpg` that is actually HTML/text, a 10,000 × 10,000 solid PNG, a 30 MB file, an SVG, a truncated image. Each must be rejected cleanly (415/413/422) without crashing the worker.
- **Headers:** `curl -sI https://cdn.../img/.../640.avif` → `content-type: image/avif`, `cache-control: public, max-age=31536000, immutable`, and on a second request an `age`/cache hit header (`x-cache: Hit`, `cf-cache-status: HIT`, `x-cache: Hit from cloudfront`).
- **Browser network tab:** mobile viewport loads a small width, not the 2560 px file; formats served are AVIF/WebP where supported; no image causes layout shift; offscreen images are lazy.
- **Private media:** an unauthenticated request to the bare URL fails; a signed URL works until expiry and then fails; another user's signed URL cannot be derived.
- **Processing time and failure state:** a malformed upload ends as `failed` with the user-visible retry/error state, not stuck `pending` forever. Log processing failures to Sentry with the image id (not the bytes).

## Definition of done

- [ ] Uploads are auth-gated, rate-limited, size-capped, magic-byte validated, and pixel-capped against decompression bombs.
- [ ] Originals are stored in a private bucket; public access is blocked; worker/admin access is least-privilege.
- [ ] Every derivative is re-encoded from a single auto-oriented master; EXIF/GPS/XMP is stripped; orientation is correct.
- [ ] A responsive width ladder exists, no upscaling, with AVIF + WebP + JPEG fallback.
- [ ] Derivative keys are immutable and versioned; changed images get new keys.
- [ ] Derivatives are served via CDN with verified cache headers and cache hits; correct `Content-Type`.
- [ ] Private media is delivered only via expiring signed URLs or an authenticated proxy.
- [ ] UI uses `srcset`/`sizes` (or provider/framework equivalent), explicit dimensions/aspect ratio, lazy loading below the fold, and an eager/high-priority LCP image.
- [ ] List APIs return derivative URLs + dimensions, not original blobs or base64.
- [ ] Verification evidence exists: EXIF-stripped check, abuse-case rejections, CDN headers, responsive sizes.

## Anti-patterns

- Public bucket with `ListBucket`/public-read; origins guessable by sequential id.
- Serving the original upload as the only image URL.
- Trusting `file.type` or the file extension.
- Client-side-only resizing/EXIF stripping (an attacker posts directly to the API).
- `sharp(input).resize(...).jpeg()` without `.rotate()` on phone photos → sideways images.
- `.withMetadata()` / `.keepExif()` on public derivatives.
- Re-encoding outputs from previously compressed outputs, repeatedly.
- Overwriting the same key on update while serving it with `immutable` cache headers (users see the old photo for a year).
- `Cache-Control: no-cache` or missing cache headers on CDN images.
- Base64/data-URL images stored in the DB or returned in JSON list endpoints.
- One 3000 px image in a 64 px avatar.
- `priority` on every image, or lazy-loading the hero.
- Generating derivatives on every request in the web server (CPU spike, no cache).
- Ignoring `Accept` / serving AVIF bytes as `image/jpeg`.
- Forgetting nested/derived images: Open Graph images, email templates, PDFs, thumbnails, and thumbnails of thumbnails.

## References

- [references/processing-pipeline.md](references/processing-pipeline.md) — validation, sharp worker code, queue handling, content addressing, animated/alpha/HEIC notes, storage layout, tests.
- [references/providers.md](references/providers.md) — Cloudinary, imgix, Cloudflare Images/R2, S3+CloudFront, Supabase Storage, ImageKit, Next.js image optimizer, with URLs, signing, and upload patterns.
- [references/delivery-patterns.md](references/delivery-patterns.md) — HTML `<picture>`/`srcset`, React/Next.js `next/image` (Next 16 `preload`, `qualities`, `remotePatterns`), React Native `expo-image`, cache headers, CDN config, responsive `sizes` guide.
