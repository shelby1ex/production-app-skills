# Image Processing Pipeline

The upload endpoint is an untrusted-input parser. Treat every byte a user sends as hostile until it has been size-checked, sniffed, decoded with limits, and re-encoded.

## 1. Storage layout

```
private-originals/                  # bucket: no public access, no CDN
  originals/{scope}/{imageId}/original           # raw upload, untouched bytes (or deleted after processing if not needed)
  quarantine/{scope}/{imageId}/...               # optional: failed uploads pending purge

public-media/                       # bucket: readable via CDN only (OAC / custom domain)
  img/{scope}/{imageId}/{version}/{width}.avif
  img/{scope}/{imageId}/{version}/{width}.webp
  img/{scope}/{imageId}/{version}/{width}.jpg
```

- `scope` is `tenantId` or `userId`. Keeping it in the key makes bulk deletes and per-tenant lifecycle policies easy; do not rely on the key for authorization (signed URLs / bucket policy do that).
- `imageId` is a random UUID/ULID. `version` is `v1` (increment only if the image is re-edited). If you prefer content addressing, use `img/{sha256}/{width}.{ext}` and store the mapping in the DB; you get dedupe and automatic immutability, but identical bytes from different tenants share a URL — acceptable for public images, **not** for private media.
- Store original dimensions and format in the DB (`width`, `height`, `format`, `bytes`), plus processing status. The client should never need to call `sharp` or `identify` on the original.

## 2. Validation layers

| Layer | Check | Why |
|---|---|---|
| Proxy / storage policy | Request body / `content-length-range` ≤ limit (e.g., 10–15 MB) | Reject before bytes hit app memory |
| Auth + rate limit | Logged-in user, per-user/IP upload rate (e.g., 20/min) | Stop disk-fill and CPU-fill abuse |
| Declared type | `Content-Type` in allowlist | First cheap filter only — not proof |
| Key policy | Server generates key/imageId; reject client-supplied paths | Prevent overwrite/prefix traversal |
| Magic bytes | Sniff header bytes (`file-type`, Pillow `format`) and require jpeg/png/webp/avif | Client can lie about MIME and extension |
| Header dimensions | Read `width`/`height` from metadata with `limitInputPixels` / `MAX_IMAGE_PIXELS`; cap pixel count | Decompression bombs (tiny file → gigabytes of RAM) |
| Decode | `failOn: "error"`, timeout; reject animations over frame cap | Corrupt/truncated inputs, CPU bombs |
| Background job | Re-encode from decoded pixels, strip metadata | Removes polyglot payloads and EXIF/GPS |

Limits to start with (tune to the product):

- File size: 10 MB for photos, 20 MB for high-res uploads; reject with `413`.
- Pixels: 50–80 MP (a 48 MP phone photo is roughly 8064 × 6048 ≈ 48.8 MP). Reject larger with `422`.
- Formats: `jpeg`, `png`, `webp`, `avif` for input. GIF animated: allow only if the product needs it (first frame still + animated WebP). HEIC: see below. SVG: reject from untrusted users.
- Dimensions: minimum 64 × 64; reject 1 × 1 tracking pixels if the UI requires real photos.

### HEIC from iPhones

Apple devices may upload HEIC/HEIF. Prebuilt `sharp` binaries do **not** decode HEIC (HEVC is patent-encumbered; it needs a custom libvips with libheif/libde265/x265). The simplest robust fix is on the client: with a web `<input type="file" accept="image/jpeg,image/png,image/webp">`, iOS Safari usually transcodes to JPEG; in native apps convert with `expo-image-manipulator` / `ImageManipulator` to JPEG before upload. Otherwise reject HEIC on the server with a helpful message ("Please upload a JPEG or PNG"). Do not silently accept HEIC and fail in the worker.

### Magic-byte sniffing examples

```ts
import { fileTypeFromBuffer } from "file-type"; // ESM-only (v17+)

const ALLOWED_MIME = new Set(["image/jpeg", "image/png", "image/webp", "image/avif"]);
const sniffed = await fileTypeFromBuffer(buffer.subarray(0, 4100));
if (!sniffed || !ALLOWED_MIME.has(sniffed.mime)) throw new HttpError(415, "Unsupported image type");
```

```python
from PIL import Image, UnidentifiedImageError

ALLOWED = {"JPEG", "PNG", "WEBP", "AVIF"}
Image.MAX_IMAGE_PIXELS = 60_000_000  # raises DecompressionBombError above this

try:
    with Image.open(io.BytesIO(data)) as im:
        if im.format not in ALLOWED:
            raise ValueError("unsupported")
        im.verify()                # checks structure without decoding pixels
    with Image.open(io.BytesIO(data)) as im:
        im.load()                  # now actually decode under the pixel cap
except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as e:
    raise HTTPException(415, "Unsupported or corrupt image")
```

Note `Image.verify()` invalidates the object — reopen before processing, as shown.

## 3. The worker

### Job model

```ts
type ImageRow = {
  id: string; tenantId: string; status: "pending" | "ready" | "failed";
  originalKey: string; baseKey: string; version: number;
  width: number; height: number; error?: string; attempts: number;
};
```

1. Upload handler: validate auth/rate/size, create `imageId`, insert row `status=pending`, hand back upload target (presigned) or accept the multipart file and enqueue the job.
2. Worker receives `{ imageId }` (not the bytes — keep queues small):
   - Load row; if `ready`, return (idempotent).
   - Download original from private bucket, re-check size cap (the bucket may contain anything if the policy was loose) and magic bytes.
   - Run the processor (below) with a timeout (e.g., 30 s per image) and bounded concurrency (CPU count, or a few per pod).
   - Upload all derivatives to the public bucket **first**, with `Content-Type` and `Cache-Control: public, max-age=31536000, immutable`.
   - Then update the row to `ready` with width/height/keys in a transaction. If the upload fails halfway, the row stays `pending`/`failed` and retries overwrite the same deterministic keys (no partial user-visible state because the row isn't `ready`).
   - On permanent failure (unsupported format, decode error, pixel cap) mark `failed` with a safe error code and delete any partial derivatives; alert if the failure rate spikes.
3. Retries: exponential backoff for transient errors (network, 5xx), max 3–5 attempts. Poison messages go to a dead-letter queue visible in monitoring. Timeouts must kill/recycle the worker to release memory.
4. Deletion: delete DB row (or mark deleted) and remove all object keys (prefix delete on `img/{scope}/{imageId}/`). A nightly reconciliation job deletes objects older than 24 h whose DB row is missing or failed.
5. Lifecycle rules on the public bucket: transition old versions to cheaper storage or expire derivatives of deleted rows; keep the current immutable derivatives hot.

### The processor

See the sharp example in `SKILL.md`. Details and pitfalls:

- **Orientation first.** `sharp(input).rotate()` (no arguments) reads EXIF orientation and bakes the rotation into pixels. Since default output strips metadata, the output has no orientation tag and displays correctly everywhere. If you use `autoOrient()` explicitly (sharp 0.34+), it is equivalent. `metadata().autoOrient` gives the upright dimensions (`width`/`height` after orientation) for the DB and for picking widths.
- **Metadata stripping is the default.** sharp converts to sRGB and removes EXIF, ICC, XMP, IPTC unless you call `keepMetadata()`, `keepExif()`, `keepIccProfile()`, `keepXmp()`, `withMetadata()`. Do not call those on public derivatives. (If color fidelity on wide-gamut images matters, test a Display P3 photo: `toColorspace("srgb")` is the intended normalization.)
- **Clone before branching.** A sharp instance is a single-use pipeline. After `.resize(...)`, call `.clone()` for each output format; running `.avif()` and `.webp()` on the same instance throws or produces wrong results.
- **No upscaling.** `resize({ width: w, withoutEnlargement: true })` and never generate widths greater than the source. If the source is smaller than your smallest ladder step (e.g., a 200 px avatar), include the source width once so there is still exactly one derivative set.
- **Aspect ratio.** Resize by width only for feeds and cards (the browser crops with CSS). If the product needs square thumbnails, generate a separate `square/{w}.{ext}` set with `resize({ width: w, height: w, fit: "cover", position: "attention" })` (or a user-chosen crop) — don't crop the main derivatives destructively.
- **Alpha.** JPEG has no alpha channel. `.flatten({ background: "#ffffff" })` before `.jpeg()`. If the source has transparency and it matters (logos, stickers), keep PNG or WebP/AVIF variants; do not convert everything to JPEG.
- **Animated images.** By default sharp reads only the first frame. For animated WebP/GIF: `sharp(input, { animated: true })` and output animated `.webp({ quality: 75, effort: 4 })`; cap frames (`metadata().pages` ≤ 200–300) and total pixels (animated pixel limit applies per page; multiply pages × width × height yourself before accepting). Do not output animated AVIF (not supported by sharp). Animated content is expensive; consider rejecting it unless the product needs it.
- **Quality defaults to start from:** AVIF `quality: 50–56, effort: 4` (effort 6–7 gives smaller files, much slower), WebP `quality: 75–80, effort: 4`, JPEG `quality: 78–82, mozjpeg: true`. Verify against real photos; screenshots and text images may need higher quality, and PNG screenshots may be smaller as PNG (`png({ palette: true, quality: 90 })`) than as JPEG.
- **Timeouts.** `.timeout({ seconds: 20 })` on the pipeline; cap worker concurrency and set container memory limits. Libvips uses `sharp.concurrency()` threads per image; inside a multi-core worker set `sharp.concurrency(1)` if you process several images in parallel to avoid thread oversubscription.
- **Deterministic keys** make reprocessing idempotent: same image → same keys, overwrite is safe until the row flips to `ready`.

### Example: server-mediated upload (Express + BullMQ-style queue)

```ts
import express from "express";
import multer from "multer";
import rateLimit from "express-rate-limit";
import { enqueueImage } from "./queue";

const upload = multer({
  storage: multer.memoryStorage(),
  limits: { fileSize: 10 * 1024 * 1024, files: 1 },
});

const router = express.Router();

router.post(
  "/api/images",
  requireAuth,
  rateLimit({ windowMs: 60_000, limit: 20 }),
  upload.single("file"),
  async (req, res) => {
    if (!req.file) return res.status(400).json({ error: "Missing file" });
    let sniffed;
    try {
      sniffed = await fileTypeFromBuffer(req.file.buffer.subarray(0, 4100));
    } catch {
      sniffed = undefined;
    }
    if (!sniffed || !ALLOWED_MIME.has(sniffed.mime)) {
      return res.status(415).json({ error: "Unsupported image type" });
    }

    const imageId = crypto.randomUUID();
    const scope = req.user.tenantId;
    const baseKey = `img/${scope}/${imageId}/v1`;
    const originalKey = `originals/${scope}/${imageId}/original`;

    await putPrivateObject(originalKey, req.file.buffer, sniffed.mime); // private bucket
    await db.images.insert({ id: imageId, tenantId: scope, status: "pending", originalKey, baseKey, version: 1 });
    await enqueueImage({ imageId });
    return res.status(202).json({ id: imageId, status: "pending" });
  },
);
```

Multer's `fileSize` limit rejects oversized bodies, but the proxy (Nginx `client_max_body_size`, platform body limits) should cap first so the process never buffers a 200 MB request. `memoryStorage` is fine with a 10 MB cap; for larger files stream to disk or use presigned direct uploads.

### Example: presigned direct upload (S3)

```ts
import { S3Client } from "@aws-sdk/client-s3";
import { createPresignedPost } from "@aws-sdk/s3-presigned-post";
import { randomUUID } from "crypto";

const s3 = new S3Client({ region: process.env.AWS_REGION });

export async function createUpload(tenantId: string) {
  const imageId = randomUUID();
  const key = `originals/${tenantId}/${imageId}/original`;
  await db.images.insert({ id: imageId, tenantId, status: "pending", originalKey: key, baseKey: `img/${tenantId}/${imageId}/v1`, version: 1 });

  const { url, fields } = await createPresignedPost(s3, {
    Bucket: process.env.PRIVATE_BUCKET!,
    Key: key,
    Expires: 300, // seconds
    Conditions: [
      ["content-length-range", 1, 10 * 1024 * 1024],
      ["eq", "$Content-Type", "image/jpeg"], // one request per allowed type, or omit and sniff later
    ],
    Fields: { "Content-Type": "image/jpeg" },
  });
  return { imageId, upload: { url, fields }, statusUrl: `/api/images/${imageId}` };
}
```

- The bucket must block public access and deny `s3:ListBucket` to the public; the browser only holds a short-lived POST policy scoped to one key.
- After upload, the client calls `POST /api/images/:id/complete`. That endpoint verifies the object exists and its size (HeadObject), enqueues processing, and refuses if the row does not belong to the caller. Alternatively, configure an S3 event notification to enqueue directly from `ObjectCreated` (sniff the key prefix, parse scope/imageId) so processing starts without a client round-trip.
- The worker still magic-byte-sniffs and re-encodes. The policy's `Content-Type` is a client promise, not a fact.

## 4. Database and API shape

```sql
CREATE TABLE images (
  id            text PRIMARY KEY,
  tenant_id     text NOT NULL REFERENCES tenants(id),
  status        text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'ready', 'failed')),
  base_key      text NOT NULL,
  version       int  NOT NULL DEFAULT 1,
  width         int,
  height        int,
  format        text,
  bytes         bigint,
  original_key  text NOT NULL,        -- never expose to clients
  error_code    text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  ready_at      timestamptz
);
CREATE INDEX images_tenant_created_idx ON images (tenant_id, created_at DESC, id DESC);
```

API responses for a `ready` image expose only what the client needs:

```json
{
  "id": "img_01J...",
  "width": 4032,
  "height": 3024,
  "status": "ready",
  "url": "https://cdn.example.com/img/t_123/img_01J.../v1/1280.jpg",
  "widths": [320, 640, 960, 1280, 1600, 1920, 2560],
  "placeholder": "L6Pj0^i_.AyE_3t7t7R**0o#DgR4"
}
```

- Build `<picture>`/`srcset` URLs on the client from `baseUrl` + `widths` (or have the server return a `srcset` string). Never expose `originalKey`, bucket names, or the private bucket URL.
- `placeholder` can be a [BlurHash](https://blurhash.dev/) / ThumbHash generated in the worker from a tiny 32 px resize (a few lines with the `blurhash` npm package or `thumbhash`). Optional, but it makes feeds feel instant.
- List endpoints return the URLs/dimensions for each image (joined or stored denormalized), not a blob. Add an index on the FK (`images.tenant_id`) per the `database-indexes` skill.

## 5. Tests to write

- Rejects: text file renamed `.jpg`, HTML with `<script>` as `.svg`, zero-byte file, truncated JPEG, 12000 × 12000 PNG (pixel cap), 15 MB file (size cap), HEIC upload.
- Accepts: JPEG with EXIF orientation 6 (assert output dimensions swapped and pixels upright), PNG with transparency (assert alpha preserved in WebP/AVIF, white background in JPEG), Display P3 photo (assert no crash, colors plausible), 200 px-wide image (assert no upscaling; single width).
- Strips metadata: use a fixture with GPS EXIF; assert `sharp(outputBuffer).metadata()` has no `exif`/`xmp`/`icc` (and `exiftool` shows none).
- Idempotency: running the job twice produces identical keys and ends `ready`; simulating object-upload failure leaves row `pending` then retry succeeds.
- Access control: public bucket blocks `GET` without CDN; private original blocks unauthenticated access; another tenant cannot read `statusUrl`/sign URLs.
- CDN headers: integration check (or `curl` recorded in the PR) shows `cache-control: public, max-age=31536000, immutable` and a cache hit header on the second request.
