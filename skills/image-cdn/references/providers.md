# Provider Recipes

Pick the provider already in the stack. Every recipe follows the same contract: **original stays private; derivatives are re-encoded or transformed by the provider; delivery goes through a CDN; private assets use expiring signed URLs; URLs are versioned/immutable.** Verify all claims against the current provider docs before launch — pricing, plan gating, and parameter names change.

## Quick comparison

| Provider | Upload | Transform on URL | Auto AVIF/WebP | Private delivery | Notes |
|---|---|---|---|---|---|
| Cloudinary | Server/SDK, signed or unsigned preset | Yes (`w_`, `c_`, `f_auto`) | `f_auto` | Authenticated type + signed URLs | Full media platform, per-transform billing |
| imgix | Source bucket/folder, no upload UI | Yes (`w`, `fit`, `auto=format`) | `auto=format` | Secure URLs (token) + private source | Caching/optimization layer over your storage |
| Cloudflare Images | API or direct upload | Variants or flexible variants | Yes (`format=auto`) | `requireSignedURLs` + `exp`/`sig` | Storage + delivery; bills per stored image |
| Cloudflare Image Resizing | Any image on your zone / R2 | Yes (`/cdn-cgi/image/...`) | `format=auto` | Cloudflare Access / signed URLs via Worker | Transform layer, not storage |
| AWS S3 + CloudFront | Presigned POST/PUT/S3 SDK | No (you run sharp/Lambda) | You generate variants | Signed URLs/cookies | Pieces you assemble; cheapest egress is still CloudFront pricing |
| Supabase Storage | SDK with RLS | Yes (`/render/image/...`) | `format=webp` etc. | Signed URLs (`createSignedUrl`) | Transformations are plan-gated; tight with Supabase Auth |
| ImageKit | SDK/API or client upload auth | Yes (`tr=w-800,...`) | `f-auto` | Signed URLs (`signed: true`) | Media library + transformations |
| Next.js `next/image` | N/A (your origin) | On-demand optimizer or custom loader | `formats` config | Not for private images by default | Framework component, not a standalone CDN |

---

## Cloudinary

**Upload (server-side, signed):**

```ts
import { v2 as cloudinary } from "cloudinary";
cloudinary.config({ cloud_name, api_key, api_secret }); // secrets only on the server

const result = await cloudinary.uploader.upload(filePathOrBufferUri, {
  folder: `uploads/${tenantId}`,
  resource_type: "image",
  overwrite: false,
  unique_filename: true,
  // Optional: apply a limit transformation eagerly, or transform on delivery
});
```

- Prefer server-mediated or signature-signed uploads. **Unsigned upload presets** let anyone holding the preset upload — if you must use one, restrict folder, format, max dimensions, max file size, and enable moderation/rate limits.
- Keep the returned `public_id`; build delivery URLs from it (don't store full transformation URLs when you can reconstruct them).
- For private media use `type: "authenticated"` on upload, then generate signed delivery URLs server-side:

```ts
const url = cloudinary.url(publicId, {
  type: "authenticated",
  sign_url: true,
  expires_at: Math.floor(Date.now() / 1000) + 600,
  transformation: [{ width: 800, crop: "limit", fetch_format: "auto", quality: "auto" }],
  secure: true,
});
```

**Delivery URL patterns:**

```
https://res.cloudinary.com/<cloud>/image/upload/f_auto,q_auto,c_limit,w_800,dpr_auto/v1712345678/<public_id>
f_auto        → AVIF/WebP/JPEG by Accept header
q_auto        → provider-chosen quality
c_limit,w_800 → resize down to 800 px wide max, never upscale
dpr_auto      → device pixel ratio-aware sizing
```

- Generate `srcset` entries by varying `w_` (320, 640, 960, 1280, …) and `c_limit`; `dpr_auto` alone is a shortcut but real `srcset` lets the browser pick exact widths.
- On-the-fly transformations are cached at the CDN edge after the first request. For high-traffic hero images (or if using Strict Transformations), create eager transformations at upload.
- **Metadata:** don't pass `image_metadata: true` / `keep_iptc` / similar flags for public images, and confirm a delivered derivative has no EXIF/GPS (`exiftool` on the downloaded file). Restrict transformations in Security settings (Strict Transformations, allowed fetch domains) so nobody uses your cloud as a free image proxy.
- **Caching:** Cloudinary's CDN caches transformation URLs; adding a version (`v...`) or using a new `public_id` busts the cache. Don't overwrite a public_id and expect immediate change.

---

## imgix

imgix is a delivery/optimization layer in front of a source (S3/GCS bucket, web folder, or private server).

**Setup:** create a source pointing at your bucket/folder, attach a custom CDN domain (`images.example.com`), enable **Secure URLs** so URLs must be signed with the source's token.

**Delivery URL pattern:**

```
https://<source>.imgix.net/<path>?w=800&auto=format,compress&fit=max&q=75
https://images.example.com/<path>?w=800&auto=format,compress&fit=max&q=75&s=<signature>
```

| Param | Meaning |
|---|---|
| `w`, `h` | Target dimensions |
| `auto=format` | Serves WebP/AVIF when the browser's `Accept` supports it |
| `auto=compress` | imgix compression tuning |
| `fit=max` / `fit=crop` / `fit=clip` | Resize behavior (`max` never upscales) |
| `ar=16:9&fit=crop&crop=faces,entropy` | Aspect-ratio cropping, smart crop |
| `q=75` or `auto=compress` | Quality |
| `fm=webp` / `fm=avif` / `fm=jpg` | Force a format |

**Signed URLs (server-side):**

```ts
import ImgixClient from "@imgix/js-core"; // formerly imgix-core-js

const client = new ImgixClient({
  domain: "images.example.com",
  secureURLToken: process.env.IMGIX_TOKEN, // server only
  includeLibraryParam: false,
});

const url = client.buildURL(`/uploads/${tenantId}/${id}.jpg`, {
  w: 800,
  auto: "format,compress",
  fit: "max",
});
```

- Keep the token server-side. Build signed URLs in API responses / server components; don't expose the token to the browser to sign its own URLs.
- imgix does not store uploads; your S3 bucket is still the source of truth. Keep originals out of the public source bucket unless the source itself is private (imgix can read a private S3 bucket via IAM, and with Secure URLs only signed requests pass).
- Secure URLs protect against URL tampering, not against someone you gave a signed URL to. For per-user private media, use short-lived signed origin URLs (imgix supports signing/proxying private origins) or a separate private delivery path.
- **Caching:** set `Cache-Control` on the origin objects; imgix caches transformed responses. Use versioned filenames for content changes (imgix keys the cache on path + query).

---

## Cloudflare Images and R2

### Cloudflare Images (managed storage + delivery)

**Upload via API:**

```bash
curl -X POST "https://api.cloudflare.com/client/v4/accounts/$ACCOUNT_ID/images/v1" \
  -H "Authorization: Bearer $CF_API_TOKEN" \
  -F "file=@photo.jpg" \
  -F "requireSignedURLs=true" \
  -F "metadata={\"tenantId\":\"t_123\"}"
```

- **Direct creator upload:** `POST .../images/v1/direct_upload` returns a one-time `uploadURL` (expires in ~30 minutes) so the browser/app uploads directly without your API key. Create one per upload after auth; record the returned image `id` from the `response`/callback or your own DB row.
- **Delivery:** `https://imagedelivery.net/<ACCOUNT_HASH>/<IMAGE_ID>/<VARIANT>`, e.g. `/public`, `/thumbnail`, `/hero`. Configure named variants in the dashboard (fixed width/height/fit/format/quality) or enable flexible variants (`/w=400,fit=cover,quality=80`). Named variants are safer (users can't invent arbitrary transforms).
- **Private delivery:** upload with `requireSignedURLs: true`, then serve signed URLs carrying `?exp=<unix>&sig=<signature>` produced with the Images signing key. Generate them server-side only, with short expiry. Follow Cloudflare's current signed-URL recipe for the exact signing string; don't hand-roll from memory.
- **Metadata/pricing:** Images is billed per image stored + delivered requests; variants are generated on delivery. Check that the account has Images enabled; for simple "resize a few public images" needs, Image Resizing on R2 may be cheaper.

### Cloudflare R2 + Image Resizing

- R2 is S3-compatible object storage with **no egress fees**. Use the S3 SDK with an R2 endpoint + R2 access keys:

```ts
import { S3Client, PutObjectCommand } from "@aws-sdk/client-s3";
import { getSignedUrl } from "@aws-sdk/s3-request-presigner";

const r2 = new S3Client({
  region: "auto",
  endpoint: `https://${process.env.R2_ACCOUNT_ID}.r2.cloudflarestorage.com`,
  credentials: { accessKeyId: process.env.R2_ACCESS_KEY_ID!, secretAccessKey: process.env.R2_SECRET_ACCESS_KEY! },
});

const putUrl = await getSignedUrl(
  r2,
  new PutObjectCommand({ Bucket: "private-originals", Key, ContentType: "image/jpeg", ContentLength: size }),
  { expiresIn: 300 },
);
```

- Browser PUT must send the same `Content-Type` (and `Content-Length`) that was signed. For stricter constraints, presigned POST with a policy works on R2 as well.
- Public delivery: attach a **custom domain** to the public R2 bucket (the free `r2.dev` subdomain is rate-limited and not for production traffic) and put it behind Cloudflare's cache.
- On-the-fly resizing: for images served through a Cloudflare-proxied hostname (custom domain on R2, or any origin behind Cloudflare), use **Image Resizing**:

```
https://cdn.example.com/cdn-cgi/image/width=800,quality=75,format=auto,fit=scale-down/uploads/abc.jpg
```

  `format=auto` negotiates AVIF/WebP via `Accept`; `fit=scale-down` avoids upscaling. Image Resizing must be enabled on the zone (paid add-on). Originals stay in the private bucket; public derivatives are in an R2 bucket behind the custom domain.
- Alternatively, run a Cloudflare Worker with an Images binding for transformations, or keep a sharp worker (below) and only use R2 + Cloudflare cache for delivery.

---

## AWS S3 + CloudFront

CloudFront caches and serves bytes; it does **not** resize or convert images. Pipeline:

1. **Private originals bucket** (Block Public Access on). Uploads via presigned POST/PUT (see `references/processing-pipeline.md` for the presigned POST code).
2. **Processing worker** (ECS/Lambda with sharp; Lambda needs a sharp layer built for Linux x64/arm64). S3 `ObjectCreated` event → SQS → worker → writes variants.
3. **Derivatives bucket** (also private; Block Public Access on). Objects written with `Content-Type: image/webp` etc. and `Cache-Control: public, max-age=31536000, immutable`.
4. **CloudFront distribution** with **Origin Access Control (OAC)** so only CloudFront can read the bucket. Bucket policy allows `cloudfront.amazonaws.com` for this distribution ARN (`AWS:SourceArn` condition). OAC replaced the older Origin Access Identity.
5. **Cache policy**: use the managed `CachingOptimized` policy or a custom one that minimizes forwarded headers/cookies/query strings. Forward `Accept` only if your origin or a function negotiates format at one URL; with distinct `.avif`/`.webp`/`.jpg` keys, don't forward `Accept` (better cache hit rate).

**Presigned GET for private media:** use CloudFront signed URLs (key group, RSA private key server-side, short expiry) for assets in a private distribution; S3 presigned GET is an alternative when serving directly from S3 (not through the CDN). Never make the bucket public to work around signing.

**Caching behavior:** origin `Cache-Control` is honored subject to the cache policy's min/default/max TTL. Invalidation is slow and limited (and costs extra beyond the free tier) — rely on new immutable keys, not invalidations. Enable access logs/metrics to confirm hit rate.

**Sharp on Lambda notes:** package sharp for the Lambda architecture; put it in a layer or bundle with `--os=linux`; cap memory (sharp needs ~2–4× the decoded pixel size) and timeout. If you don't want to run this, use a managed image CDN in front of S3 instead.

---

## Supabase Storage

**Buckets and RLS:**

- Create two buckets: `originals` (private) and `media` (public unless all media is private).
- Restrict uploads with RLS policies on `storage.objects`, for example allowing users to insert only into a folder named after their user id:

```sql
create policy "users upload to own folder"
on storage.objects for insert to authenticated
with check (
  bucket_id = 'originals'
  and (storage.foldername(name))[1] = auth.uid()::text
);
```

- Configure bucket-level `file_size_limit` and `allowed_mime_types` in the bucket settings as a first filter. The server/worker must still sniff and re-encode.
- The anon key is public; RLS is the security boundary for direct client uploads. Never ship the service-role key to a client.

**Delivery and transformations (plan-dependent):**

```
Public:  https://<project>.supabase.co/storage/v1/object/public/media/<path>
Render:  https://<project>.supabase.co/storage/v1/render/image/public/media/<path>?width=800&quality=75&resize=contain
Signed:  https://<project>.supabase.co/storage/v1/object/sign/media/<path>?token=...
Render signed: /storage/v1/render/image/sign/media/<path>?token=...&width=800
```

- `resize` options include `cover`, `contain`, `fill`; check current docs for `format` support. Image transformations are a paid add-on on some plans — verify the project's plan before relying on `/render/image/`.
- Private files: `await supabase.storage.from("media").createSignedUrl(path, 3600)` on the server; pass the short-lived URL to the client. For transformed private images, generate the signed URL and apply the render endpoint (or `transform` option where supported) — check docs for the version you run.
- **Next.js:** Supabase documents a `next/image` loader that maps `width`/`quality` to the render endpoint. Confirm it uses a public bucket or signed URLs appropriately; don't route private images through the default Next.js optimizer (it does not forward auth headers).
- **Caching:** public object URLs are served by Supabase's CDN; use unique versioned paths per upload (`{tenant}/{imageId}/v1/...`). Overwriting the same path may serve cached content.

---

## ImageKit

**Upload (server-side):**

```ts
import ImageKit from "imagekit"; // Node SDK, server-side only

const imagekit = new ImageKit({ publicKey, privateKey, urlEndpoint });

const result = await imagekit.upload({
  file,                              // Buffer or base64
  fileName: `${imageId}.jpg`,
  folder: `/uploads/${tenantId}`,
  useUniqueFileName: true,
  transformation: { pre: "w-2560,c-limit" }, // optional stored pre-transform
});
```

- **Client-side uploads:** fetch short-lived auth params from your server (`imagekit.getAuthenticationParameters()`; includes `token`, `expire`, `signature`) and let the client upload directly to ImageKit with the public key. Keep the private key on the server; rate-limit the auth endpoint per user.
- **Delivery:**

```
https://ik.imagekit.io/<urlEndpoint>/uploads/t_123/abc.jpg?tr=w-800,h-600,c-maintain_ratio,q-auto,f-auto
```

  Chain transforms with commas inside `tr`: `w-800`, `h-600`, `c-at_max`/`c-maintain_ratio`/`c-force`, `q-auto`, `f-auto` (AVIF/WebP via `Accept`), `dpr-2` (see the current ImageKit transformation list for more).
- **Private media:** generate signed URLs on the server (`imagekit.url({ path, signed: true, expireSeconds: 600, transformation: [...] })`), which adds `ik-token`, `ik-expire`, `ik-signature`. Never expose the private key.
- **Caching:** ImageKit caches transformed URLs at the edge; unique paths per image version.

---

## Next.js built-in image optimizer

If the app is Next.js, `next/image` is already a solid delivery component. It is an **optimizer**, not a CDN: pair it with a CDN in front (or use Vercel) and still store originals privately.

```ts
// next.config.ts (Next.js 16)
import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  images: {
    remotePatterns: [
      { protocol: "https", hostname: "cdn.example.com", pathname: "/img/**", search: "" },
    ],
    formats: ["image/avif", "image/webp"], // default is ["image/webp"]
    qualities: [75, 85],                   // required in Next.js 16; default is [75]
    minimumCacheTTL: 14400,                // default 4 hours
    // maximumRedirects: 0,
    // maximumResponseBody: 5_000_000,
  },
};
export default nextConfig;
```

- `priority` is deprecated in Next.js 16. For the LCP image use `preload` to insert a preload hint, and add `fetchPriority="high"`; `loading="eager"` alone only disables lazy loading. Default is `loading="lazy"`.
- `qualities` allowlist is required in Next 16: requesting an unlisted quality is coerced (or 400 on the direct endpoint).
- `remotePatterns` must be as specific as possible — the optimizer fetches URLs from your server's network. Never use `domains` (deprecated) or wildcard host+path. `dangerouslyAllowSVG` is off by default and should stay off; SVG should be `unoptimized`.
- The default loader does **not** forward auth headers or cookies to the image source, so it cannot fetch private images. For private media, either use a short-lived signed URL with `unoptimized`, or skip the optimizer and serve signed CDN URLs.
- Use `sizes` whenever the image is responsive (`fill` or CSS makes it fluid); with `sizes`, Next.js generates a full width `srcset`. For fixed-size images, `width`/`height` are enough.
- To use a real image CDN instead of the built-in optimizer, set `images.loader: "custom"` + `loaderFile` implementing `({ src, width, quality }) => url` (or pass the provider's loader component). Most `images.*` security options then no longer apply — the loader must validate inputs itself.
- Self-hosted optimizer writes to disk (`<distDir>/cache/images`), default cache up to ~50% of free disk (`maximumDiskCacheSize` can cap it) and re-optimizes on cache loss. For large traffic, put a CDN in front and consider a provider loader (offloads resizing entirely).
- `unoptimized` for GIFs/SVGs/small icons.

---

## Minimal custom stack (any language)

If you build it yourself:

1. Object storage with private + public buckets (S3, R2, GCS, Azure Blob).
2. Upload API with validation + unique `imageId` + status row (see `references/processing-pipeline.md`).
3. Queue + worker using `sharp` (Node), `libvips`/`Pillow` (Python), `govips`/`imaging` (Go), or `image` crate (Rust) to produce the width ladder in AVIF/WebP/JPEG, metadata stripped.
4. Public bucket behind a CDN (CloudFront, Cloudflare, Fastly, Bunny) with immutable caching.
5. Private bucket signed via CDN signed URLs or short-lived storage presigned GETs.

That is ~300 lines of worker code plus infrastructure. Use a managed provider when speed to market matters more than the per-transform fee.
