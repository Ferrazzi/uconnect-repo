# UConnect Server — Roadmap

Last updated: 2026-12-15

## Current Versions
| App | Version |
|-----|---------|
| UConnect Download | 0.4.5 |
| UConnect Note | 0.3.3 |
| UConnect Foto | 0.1.4 |
| UConnect Video | 0.1.4 |

---

## Phase A — Audit & Bug Fixes

### Download Server 0.4.5
- 🟢 HTTP/HTTPS download queue with resume
- 🟢 Torrent/magnet support via Transmission RPC
- 🟢 MEGA public file downloads
- 🟢 Browser verification flow
- 🟢 Folder destination picker
- 🟢 Responsive Umbrel-inspired UI
- 🟢 i18n (English + Italian)
- 🟢 Optional UConnect credentials (scrypt)
- 🟢 8 unit tests passing
- 🟢 MEGA sidecar persistent state (npm ci runs only when package-lock.json changes)

### Note Server 0.3.3
- 🟢 Notes with title/body/tags/groups/contacts/media
- 🟢 Checklist migration
- 🟢 Trash/restore/purge with attachment cleanup
- 🟢 Atomic writes (fsync)
- 🟢 Responsive Umbrel-inspired UI
- 🟢 i18n (English + Italian)
- 🟢 5 unit tests passing

### Foto Server 0.1.4
- 🟢 Upload sync with SHA256 verification
- 🟢 Duplicate detection
- 🟢 Timeline by day/month/year
- 🟢 Folder-based and virtual albums
- 🟢 Favorites and trash
- 🟢 Search
- 🟢 Views: Photos, Videos, Live, Screenshots, Panoramas, 360°
- 🟢 Memories (one per month)
- 🟢 Web upload with drag-and-drop
- 🟢 Photo thumbnails via Pillow (560px cached)
- 🟢 Basic EXIF extraction
- 🟢 Responsive Umbrel-inspired UI
- 🟢 i18n (English + Italian)
- 🟢 Pillow + pillow-heif persistent runtime cache (installs once, survives restarts)
- 🟢 HEIC/HEIF support via pillow-heif
- 🟢 `tmdb.svg` conditionally included (no 404 on Photos-only instances)
- 🟢 NFO year parsed as integer
- 🟢 6 new tests (albums, views, search, tmdb.svg, plus shared runtime check)
- 🔴 No video thumbnails (FFmpeg not available)
- ⚪ No GPS map view
- ⚪ No EXIF info panel in viewer
- ⚪ No slideshow
- ⚪ No multi-select
- ⚪ No pinch-to-zoom in viewer
- ⚪ No configurable cache limit
- ⚪ No "on this day" memories
- ⚪ No duplicate detection UI

### Video Server 0.1.4
- 🟢 Catalog with categories (movies, TV, personal)
- 🟢 TMDB integration (search, match, batch)
- 🟢 NFO parsing
- 🟢 Episode detection (S01E01)
- 🟢 Playback position/duration tracking
- 🟢 Favorites and search
- 🟢 Local poster/art discovery
- 🟢 Direct file streaming (Range requests)
- 🟢 Responsive Umbrel-inspired UI
- 🟢 i18n (English + Italian)
- 🟢 Duplicate CSS `:root` declarations removed
- 🟢 2 new tests (multiple categories, favorites/continue watching)
- 🔴 No series/season/episode DB hierarchy — episodes are flat items
- ⚪ No FFmpeg/FFprobe integration
- ⚪ No transcoding or HLS streaming
- ⚪ No video thumbnails
- ⚪ No subtitle support
- ⚪ No track selection
- ⚪ No watched/unwatched state (only position)
- ⚪ No collections
- ⚪ No next-episode / auto-play next
- ⚪ No homepage with continue watching + next episode logic

---

## Phase B — Android Verification (0.4.3)
- 🟢 Native Java UI with custom views
- 🟢 Dashboard, file manager, notes, downloads
- 🟢 Photo/video sync with SHA256 and JobScheduler
- 🟢 SAF folder selection
- 🟢 Bidirectional sync (upload, download, both)
- 🟢 Configurable interval and constraints
- 🟢 Cinema detail page (poster, cast, metadata)
- 🟢 Drawer with 4 groups
- 🟢 15+ regression tests
- 🔴 Rehashes ALL files every sync run (no incremental index)
- 🟡 VideoView instead of ExoPlayer/Media3
- ⚪ No gallery timeline in Photos
- ⚪ No albums, trash, EXIF, GPS map, slideshow
- ⚪ No series/season grouping
- ⚪ No HLS/transcoding support
- ⚪ No subtitle/track selection
- ⚪ No PiP
- ⚪ No offline downloads

---

## Phase C — Foto Sync Optimization
- ⚪ Incremental SHA256 indexing (skip unchanged files by mtime+size)
- ⚪ Bake Pillow + pillow-heif into Docker image
- ⚪ FFmpeg video thumbnail generation
- ⚪ HEIC/HEIF full support
- ⚪ Sync progress on web UI
- ⚪ Sync log
- ⚪ Conflict resolution
- ⚪ Configurable cache limit
- ⚪ Android incremental sync (avoid full rehash)

---

## Phase D — Video 0.2.0 (Catalog)
- ⚪ Series/season/episode DB hierarchy
- ⚪ Multiple typed libraries
- ⚪ Season screens and episode lists
- ⚪ Series grouping and ordering
- ⚪ TMDB for seasons and episodes
- ⚪ Cast and crew pages
- ⚪ Genre and year filters
- ⚪ Watched/unwatched state
- ⚪ Continue watching with next episode
- ⚪ Recently added section
- ⚪ Collections
- ⚪ Homepage redesign

---

## Phase E — Video 0.2.1 (FFmpeg Engine)
- ⚪ FFmpeg/FFprobe in Docker image
- ⚪ Media analysis (codec, resolution, bitrate, tracks)
- ⚪ Automatic video thumbnails
- ⚪ Media info cache

---

## Phase F — Video 0.3.0 (Streaming)
- ⚪ HLS streaming
- ⚪ Direct Play / Direct Stream / Transcode modes
- ⚪ Adaptive quality
- ⚪ Seeking and resume
- ⚪ FFmpeg process management
- ⚪ Session limiting

---

## Phase G — Advanced Player
- ⚪ ExoPlayer/Media3 on Android
- ⚪ Subtitle support (SRT, WebVTT, ASS)
- ⚪ Track selection (audio/subtitle)
- ⚪ Quality selection
- ⚪ PiP on Android
- ⚪ Browser player improvements

---

## Phase H — Premium Features
- ⚪ Offline downloads
- ⚪ User profiles
- ⚪ Parental controls
- ⚪ Android TV

---

## Progress: ~35% of Phase A–D complete
