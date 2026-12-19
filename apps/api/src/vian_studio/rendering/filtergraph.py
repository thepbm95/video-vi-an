"""`FilterGraphBuilder`: a validated timeline + resolved assets -> one FFmpeg command plan.

The builder is pure (no I/O, no process). Its result is an argument LIST (never a shell string)
plus the files the command needs next to it:

- no untrusted text reaches the command or the filtergraph: overlay text lives in staged UTF-8
  files read by `drawtext=textfile=` (`expansion=none`), and the font is staged as `font.ttf`;
  the graph only contains numbers, fixed filter names and those fixed bare file names, so there
  is nothing to escape (this also sidesteps Windows drive-letter colons and backslashes).
  The command runs with the staging directory as its working directory (`FfmpegPlan.staged`).
- video: every clip is cut by input seeking (`-ss/-t`), frame-rate normalised, scaled to cover the
  frame and centre-cropped (`smart_9_16` and `center_9_16` are both this centre crop; there is no
  smart cropper and nothing is warned about it), then joined with hard cuts (`cut`, `match_cut`;
  one n-way `concat`) or, for `dissolve`, `fade_black`, `slide`, `zoom` and the eleven more in
  `XFADE_TRANSITIONS` (slides, wipes, circles, `fade_white`, `blur`, `radial`, `pixelize`), with a
  short `xfade` (`fade`, `fadeblack`, `slideleft`, `zoomin`, `wipeleft`, ...) that overlaps the two
  clips. A custom transition (`CUSTOM_TRANSITIONS`) draws the same window with a filter chain of
  its own over A's tail and B's head (lead-in + overlap + settle, `CustomTransition`), so it lasts
  exactly as long as that xfade; without room it falls back to an xfade. The render keeps the
  PLANNED length: the clip before a soft transition is made longer by the overlap, read further
  into its scene. When the scene (or the source file) has less left than the planned overlap, the
  overlap shrinks to what is left, so no frame is ever held; under `MIN_SOFT_OVERLAP_MS` the
  boundary becomes a hard cut (`effective_overlaps`). Only when how far the scene may be read is
  unknown is the clip's last frame held for the overlap (`tpad=stop_mode=clone`). Every clip
  therefore starts at its planned `timeline_in_ms`, so on-screen text, the voice-over and the
  storyboard frames line up 1:1 with the picture.
- scene edges: scene bounds come from a 24 fps proxy of 30 fps files, so a clip reading right up to
  a recorded boundary can include one frame of the neighbouring shot. The first and last
  `SCENE_EDGE_GUARD_MS` of a scene are unreadable (`scene_read_bounds`, applied when the assets are
  built); a clip or panel reads only inside `[readable_from_ms, readable_until_ms]` and holds its
  first/last readable frame for what is missing (`tpad` start/stop clone), the kept source audio
  is delayed by the same span; its place and length on the timeline never change.
- audio: source audio is padded/trimmed to each clip (a missing track becomes silence),
  loudness-normalised, ducked under the voice-over by side-chain compression when the plan
  asks for it, and mixed with the voice-over and licensed music (only inputs the caller resolved
  by approved asset id); a limiter keeps the peak below clipping.
- text effects (planning/effects.py): `pop` and `fade` are drawtext `fontsize`/`alpha` expressions
  of `t`; `typewriter` and `highlight` draw one drawtext per word at its measured place
  (`subtitles.word_boxes`, `y_align=font`) over one `drawbox`. `wave`, `bounce`, `slide_in`,
  `shake_text`, `color_shift` and `karaoke` (`_animated_words`) do the same with `x`/`y`/`alpha`
  expressions of `t` per word (each word's text still in its own staged file, `expansion=none`),
  keep every word within its block's padding (+ at most 12 px, never outside the safe zone), and
  draw the two-layer ones (white + accent) only up to TWO_LAYER_MAX_WORDS words (else as `fade`,
  warning `text_animation_simplified`). `slam` (`_slam_words`) draws the words in chunks of 2-3,
  each chunk punching in from up to 1.3x about its own centre (less where its block and the safe
  zone leave no room) and settling in 130 ms. `marker` (`_marker_words`) wipes an accent block
  left to right behind the `highlight_text` phrase (five stepped `drawbox`es) and turns the words
  on it dark. `punch` (`_punch_text`) starts the hook up to 2.7x its size over a narrower wrap
  (as big as the safe zone allows) and settles it in 0.6 s while the first clip's picture is
  pulled back from 124 % (`_pull`); where that cannot be drawn it is `pop`. An overlay without
  animation is drawn exactly as before.
- text looks (`render_text_looks`, off by default; off, or with no `look` anywhere, the graph is
  the old one): an overlay with a drawable `look` is one PNG (`look_layout.look_text`: wrapped in
  the timeline's font pack, the placement's turn baked in by Pillow) staged by hash and read with
  `IMAGE_INPUT_ARGS`, overlaid centred on its box (`_look_chains`) with none/fade/pop/up (any
  other animation: fade, `text_animation_simplified`); its box is the picture's, in
  `FfmpegPlan.layouts` and in what every other layer keeps clear of (`_text_windows`). The text
  layers keep overlay order, above the checklist, below the end card. A look not drawable is plain
  text (`text_look_skipped`).
- text looks, T11e (same flag): the other seventeen looks (`text_looks_more`) move in their own way
  when the overlay's animation is none or one this path does not know (`look_motion`): geq wipes
  (11, 14, 23, 25) and sheens (20, 31) on a stream cut to the motion's window, the held picture
  after it; stamp, zoom, elastic, split; words, letters or parts as their own pictures (9, 10, 27,
  30). fade, pop or slide_in keep the generic motion. At most `render_expensive_looks` (1) of the
  costly looks keep their geq, the rest fade (`look_cost_capped`); a label look (16b, 16c) over a
  clip with no verified dish is not drawn (`label_look_skipped`); a look with no position and
  no placement goes to the top or bottom, away from the dish of its clip (`dish_place`).
- placed text (`TextOverlay.placement`, plain drawtext): unturned, the block is drawn centred on the
  placement's x (`x=<centre>-text_w/2`; at the frame's middle the old `(w-text_w)/2`); turned,
  it takes the layer path (`_TurnedText`): its lines are drawn on a canvas that IS the block's
  40 % black box (`color`, so the box keeps its alpha; `drawtext` on a transparent canvas
  would thin it), turned by `rotate` on a transparent canvas and overlaid centred where the block
  sits, in overlay order with the other text. It keeps none, fade and pop (the turned picture
  scaled per frame, like a look); any other animation is drawn as fade
  (`text_animation_simplified`). Without a placement nothing changes.
- motion (planning/effects.py), applied after the 9:16 scale/crop and trim, same size and length:
  `perspective` (a window 1/zoom of the frame, centred or, with a `focus`, moved toward it and
  kept inside the frame, sampled sub-pixel per frame: no pixel steps) for zoom_in/zoom_out/
  push_in, `vignette` around `focus` for spotlight; pan_left/pan_right/pan_up/pan_down move a
  window of 1/PAN_ZOOM across the frame, shake jiggles one for its first 700 ms, swing tilts the
  whole picture by +-4 degrees (`rotate`) and crops it back to the frame size. freeze_push
  holds one frame of the clip (`loop`, size 1) from the start of its tail to the end of its slot
  and pushes in to 130 % over that tail (`freeze_plan`); the stream is cut back to the same
  length, so the slot never changes; a clip under 800 ms is drawn as push_in (warning).
  speed_ramp and boomerang re-time the clip's own frames inside its slot (same frames in as out,
  so the slot, the soft-transition overlap and everything timed on it never move): speed_ramp
  plays its first part at 2x, the next at 0.5x (`minterpolate` blend, only there) and the rest
  at 1x (`ramp_plan`); boomerang plays a short part forward, backward and forward again, the
  turn frames not repeated (`boomerang_plan`), and the stream is cut back to its length. Both
  are built from split/trim/concat chains with pads `sr<clip>x` / `bm<clip>x`; the sound of
  such a clip is silence of its length; a clip too short is drawn without motion (warning).
  rack_focus, letterbox and shutter act on the first moments of a clip (the slot never moves):
  rack_focus is a chain of eleven `gblur`, each enabled on its own frames (`rack_windows`), with a
  6 % zoom that settles; letterbox slides two black bars (`color` + `overlay`, pads `lb<clip>x`)
  off from 28 % of the height each (never a black half: K4), holds 0.1 s, then slides off in 0.85 s
  (ease-out cubic); shutter holds one frame
  (`loop`) behind a white flash and a photo border while it pushes 105 -> 100 % and then plays
  on, cut back to the slot (`shutter_plan`; the sound of that clip is silence). A clip too short
  for one of them is drawn without motion.
- numeral (`VideoClip.numeral`, put there by code for the Top 3 items): `_numerals` draws a big
  digit on its own transparent canvas the size of the safe zone, overlaid on the joined picture
  at the clip's start before the text chain (so text stays on top); the digit shrinks from 148 %
  in 0.88 s, fades in and out over 1.2 s and sharpens in two blur stages. Not drawn on a clip
  that is not single-layout, for a value outside 1-9 or with under 0.5 s of video left.
- stickers (`VideoClip.sticker`, rendering/sticker.py): a 512x512 emoji PNG (a second `png_pipe`
  input per sticker, looped from its one frame) pops up in the first corner of the safe zone
  (bottom_right, bottom_left, top_right, top_left) that no text box or numeral on screen meets
  while it is up, 35 % into its clip (at least 300 ms) for 1.8 s: rotated (+-4 degrees, arriving
  14 degrees further round) on a transparent canvas, scaled per frame (`scale eval=frame`: back-out
  pop from half size, shrink to 85 % as it leaves), faded on its alpha channel, overlaid centred
  on the corner above the picture and the numeral and below the text. No free corner or no picture
  file: left out with a `sticker_skipped` warning; under 0.7 s to live: left out silently.
- steam (`VideoClip.steam`, rendering/overlays.py): rising hot vapour above the clip's `focus` (the
  upper middle without one), made by code (two scrolling noise textures, thresholded to wisps,
  shaped, then the ALPHA of a warm white layer that is overlaid on the picture: a source of its own,
  no asset file). Starts 100 ms into its clip for at most 4 s, above the numeral and the sticker
  and below the text. A clip under 1.5 s or not single-layout draws none (`steam_skipped` warning).
- glass tag (`VideoClip.glass_tag`, rendering/overlays.py): a frosted-glass tag with the name of
  the dish the timeline VERIFIED for the clip (`dish_names_by_clip`: a `dish_name` claim not
  flagged for review that cites the clip's scene): a copy of the picture behind it, blurred,
  whitened and cut to a rounded rectangle with the name drawn on that copy (`glass_<clip>.txt`,
  `expansion=none`), so glass and name fade and slide in as one picture. At least 48 px, inside the
  safe zone, in the first place (left/right at four heights) that no text box, numeral or other
  tag meets while it is up; stickers keep clear of it. Over the steam, below the text. No verified
  name, no place, a clip that is too short or not single-layout: left out with a
  `glass_tag_skipped` warning.
- checklist (`VideoClip.tick`, put there by code, `apply_checklist`): the verified dish names of
  the video, one line each in the order the dishes first come on, a line ticked 400 ms after its
  clip starts. The block is a few PNG pictures (`check_<n>.png`, n lines ticked, drawn with Pillow:
  dark pills, rings, green ticks) joined one after the other into one stream and overlaid once,
  with the names as `drawtext` of staged files (`check_<line>.txt`) over them; at least 48 px. It
  takes the first place - the top of the safe zone, then its foot - that no text, numeral (grown
  12 %) or panel label meets while it is up, so it never shares the picture with a Top 3 numeral
  (that lives in the middle). Tags and stickers keep clear of it. Above the steam and the tags,
  below the text. No place, or a dish without a verified name: left out with a
  `checklist_skipped` warning.
- look (planning/effects.py): a mild colour filter after the motion (`_look`), on a one-panel
  clip or on the own scene of a split clip only; text, panel labels and the end card are drawn
  after it and never change.
- layouts: a split2/split3 clip stacks its own scene and its panels (`vstack`, each cut from its
  own input and covered/cropped to 1080x(1920/rows)); the audio is the clip's own; panel labels
  are drawn on the stack where `place_panel_labels` puts them (top of their panel, else its
  bottom, never over the clip's on-screen text; a label with no free place is left out with a
  `panel_label_dropped` warning; the render validator uses the same function). A side2 clip puts
  its scene and its one panel side by side (`hstack`, each cell half the frame width) and a grid4
  clip makes a 2x2 grid (`xstack`, the scene top-left, each cell half width and half height); both
  carry no labels. A pip clip keeps its scene full-frame and overlays its one panel as a small
  inset (36 % of the width, 9:16, white 6 px border) in the first corner (top-right, top-left,
  bottom-right, bottom-left) that meets no on-screen text box (`place_pips`; none free: top-right
  and a `pip_over_text` warning); no labels.
  A polaroid clip keeps its scene full-frame as a blurred, darkened backdrop (shrunk to 1/6,
  `gblur`, `eq`, enlarged) and lays its 2 or 3 panels over it as photo cards: each card is padded
  with a white border (thicker at the bottom), shadowed, tilted on a transparent rgba canvas
  (`rotate`, angles -6, +4, -3 degrees) and overlaid at its place, fading in and settling 250 ms
  after the card before it. The cards are laid out clear of the clip's on-screen text boxes
  (`place_polaroids`: moved and, if need be, down to 75 % as big and closer together; with no
  room left the best layout and a `polaroid_over_text` warning). The clip's stream ends as
  full-frame yuv420p like any other; no text.
- end card: when the timeline asks for one AND the caller resolved saved restaurant info, a 2.5 s
  `color` segment with the card's lines (and the map, `png_pipe`, overlaid) is concatenated after
  the script; the sound is padded to it and the expected length includes it
  (`effects.rendered_duration_ms`). A card that does not fit goes without its map, then without
  its invitation (`end_card_invite_dropped`), then is skipped (`end_card_skipped` warning); a
  map left off for lack of room warns `end_card_map_dropped`; it never fails the render. The
  storyboard time points (editorial QC) cover the script only, never the card.
"""

import logging
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple, Protocol

from vian_studio.config import Settings
from vian_studio.domain.errors import VianError
from vian_studio.media.ffmpeg import IMAGE_INPUT_ARGS, SAFE_INPUT_ARGS
from vian_studio.planning.effects import (
    CHECKLIST_MIN_DISHES,
    END_CARD_MS,
    STEAM_NEEDS_LID_TIME,
    dish_names_by_clip,
    rendered_duration_ms,
)
from vian_studio.planning.schemas import (
    FOCUS_MOTIONS,
    Focus,
    Placement,
    TextOverlay,
    Timeline,
    TimelineDraft,
    VideoClip,
)
from vian_studio.rendering.annotations import (
    AnnotationPlan,
    annotation_chains,
    place_annotations,
)
from vian_studio.rendering.audio_policy import keeps_source_audio
from vian_studio.rendering.cgi_transitions import CGI_TRANSITIONS
from vian_studio.rendering.collage import (
    BACKDROP_BRIGHTNESS,
    BACKDROP_SATURATION,
    BACKDROP_SHRINK,
    BACKDROP_SIGMA,
    CARD_DROP,
    CARD_SHADOW_ALPHA,
    PIP_CORNERS,
    Card,
    Rect,
    card_entrance,
    card_size,
    even,
    fit_polaroid,
    pip_rect,
    pip_size,
)
from vian_studio.rendering.dish_place import place_by_dish
from vian_studio.rendering.effect_place import clamp_centre, safe_bounds, turned_extent
from vian_studio.rendering.end_card import (
    CARD_BACKGROUND,
    EndCardContent,
    EndCardLayout,
    plan_end_card,
)
from vian_studio.rendering.look_layout import (
    DEFAULT_FONT_PACK,
    LookText,
    look_text,
    text_box,
    unverified_labels,
)
from vian_studio.rendering.look_motion import (
    GENERIC_CHOICES,
    MAX_PIECES,
    OWN_MOTION,
    SHINES,
    WIPES,
    Shine,
    Wipe,
    capped_overlays,
    expensive_limit,
    layer_chains,
    piece_chains,
)
from vian_studio.rendering.overlays import (
    CHECK_HOLD_MS,
    CHECK_NUMERAL_GROWTH,
    GLASS_SLIDE,
    NUMERAL_LIFE_MS,
    STEAM_MIN_MS,
    ChecklistPlan,
    ChecklistRow,
    GlassTagPlan,
    SteamPlan,
    checklist_candidates,
    checklist_chains,
    checklist_pixels,
    checklist_png,
    checklist_tick_time,
    fit_checklist,
    fit_glass_text,
    free_place,
    glass_candidates,
    glass_chains,
    glass_timing,
    placed_steam_rect,
    steam_chains,
    steam_rect,
    steam_timing,
)
from vian_studio.rendering.region_avoid import (
    FrameRegions,
    faces_under,
    focus_from_dish,
    window_regions,
)
from vian_studio.rendering.source_text import (
    SourceBox,
    boxes_in_window,
    clip_spans,
    free_position,
    overlaps,
)
from vian_studio.rendering.sticker import (
    STICKER_BACK,
    STICKER_FADE_IN_MS,
    STICKER_OUT_MS,
    STICKER_OUT_SCALE,
    STICKER_POP_FROM,
    STICKER_POP_MS,
    STICKER_SIZE,
    STICKER_SOURCE_PX,
    STICKER_TILT,
    STICKER_TILT_FROM,
    StickerTiming,
    corner_rects,
    free_corner,
    rotated_canvas,
    sticker_extent,
    sticker_path,
    sticker_tilt,
    sticker_timing,
    widened,
)
from vian_studio.rendering.subtitles import (
    BOX_PADDING,
    LINE_HEIGHT,
    MIN_READABLE_SIZE,
    PANEL_LABEL_GAP,
    READABLE_STYLES,
    REF_HEIGHT,
    REF_WIDTH,
    SAFE_ZONE,
    ApproxMeasure,
    PillowMeasure,
    SafeZone,
    TextLayout,
    TextLayouter,
    TextMeasure,
    WordBox,
    highlighted_words,
    panel_label_top,
    punch_peak,
    slam_chunks,
    slam_peak,
    word_boxes,
)
from vian_studio.rendering.text_collide import Avoid, dish_box, separate_texts
from vian_studio.rendering.text_looks_more import LookPiece, look_pieces
from vian_studio.rendering.threejs.effects import APPROVED_EFFECTS
from vian_studio.rendering.threejs.feasibility import (
    LOGO_CLEAR,
    LOGO_TEXT,
    NO_ROOM,
    OVERLAY_WINDOW,
    Skip,
    camera_moves,
    custom_room,
    frame_ms,
    no_room_reason,
    overlay_skip,
    overlay_window,
    planned_overlap_ms,
    shortened_overlap,
    skip,
    steam_skip,
    transition_cut,
    transition_skip,
)
from vian_studio.rendering.threejs.feasibility import (
    MIN_SOFT_OVERLAP_MS as MIN_SOFT_OVERLAP_MS,  # noqa: PLC0414 (re-exported: tests read it here)
)
from vian_studio.rendering.threejs.graph import (
    TAP_VIDEO,
    TRANSITION_TIMING,
    SceneCues,
    Site,
    TapPlan,
    ThreeJsLayer,
    frames_at,
    jpeg_frames,
    logo_height,
    overlay_chains,
    overlay_site,
    site_warning,
    swap_frame,
    tap_dirs,
    transition_chains,
)

logger = logging.getLogger(__name__)

AUDIO_RATE = 48_000
FONT_NAME = "font.ttf"
SOURCE_LUFS = -16
VOICE_LUFS = -16
MUSIC_LUFS = -28  # a quiet bed under kept source audio
# With the source audio muted the music IS the bed: louder alone, and still well under the -16 LUFS
# voice (and ducked further while it speaks).
MUSIC_BED_LUFS = -22
MUSIC_ALONE_LUFS = -18
LIMITER = 0.89  # about -1 dBFS
ACCENT_COLOR = "0xFFD54A"  # highlighted words (warm yellow)
POP_MS = 300  # pop: POP_FROM -> 100% size and alpha 0 -> 1
POP_FROM = 0.6  # pop starts at 60% size: a clear bounce in
FADE_MS = 300  # fade: alpha ramps in and out
# A text look (`render_text_looks`) moves as one picture: none, fade, pop (from POP_FROM, easing
# out, no overshoot) or up (rises LOOK_UP_PX into place over LOOK_UP_MS while it fades in). Any
# other animation is drawn as fade (warning `text_animation_simplified`).
LOOK_MOTIONS: dict[str, str] = {"none": "none", "fade": "fade", "pop": "pop", "slide_in": "up"}
LOOK_UP_PX = 60
LOOK_UP_MS = 450
# The motions a look can have of its own (look_motion), besides none, fade, pop and up.
OWN_BASE_MOTIONS = frozenset({"wipe", "stamp", "zoom", "elastic", "split", "pieces", "blur"})
# A turned plain overlay (layer path, `_TurnedText`) moves as one picture too: none, fade or pop.
TURNED_MOTIONS = ("none", "fade", "pop")
# Its border is drawn over the canvas's 40 % box, where drawtext blends the alpha channel toward
# the colour's own alpha: 0.94 leaves about 91 % black, as black@0.85 over the box on the picture.
TURNED_BORDER_COLOR = "black@0.94"
# The canvas a turned overlay is drawn on is this many font heights high a line (drawtext's own
# text height, the box included, is at most about 1.4 for the usual fonts), so the box that hugs
# the text never meets its edge.
TURNED_LINE_ROOM = 1.5
TYPEWRITER_MAX_MS = 1_000  # all words are on screen after at most 1 s
# Per-word text animations (`_animated_words`). Amounts are px in the 1080x1920 frame (multiplied
# by the render scale). A word may leave its block by TEXT_REACH px at most, and never the safe
# zone: the block has BOX_PADDING of empty room around the words, so these amounts stay inside it.
TEXT_REACH = 12
BOX_OPEN = 0.18  # a fading word starts to move its box at this much of its fade ...
BOX_READABLE = 0.45  # ... and the box is never smaller than its words from this much of it
BLOCK_BOX_ALPHA = 0.4  # the block's black box behind per-word text (drawtext's boxcolor black@0.4)
WAVE_AMPLITUDE = 8  # wave: each word bobs +-8 px ...
WAVE_PERIOD_S = 1.2  # ... once every 1.2 s ...
WAVE_PHASE = 0.6  # ... each word 0.6 rad behind the one before ...
WAVE_RAMP_MS = 300  # ... easing in from rest over the first 300 ms
BOUNCE_MS = 450  # bounce: each word falls and settles in 450 ms ...
BOUNCE_STEP_MS = 60  # ... words 60 ms apart ...
BOUNCE_DROP = 30  # ... from at most 30 px above (less where the safe zone is near) ...
BOUNCE_ALPHA_MS = 120  # ... fading in as it starts to fall
SLIDE_MS = 300  # slide_in: each word slides in over 300 ms ...
SLIDE_STEP_MS = 50  # ... words 50 ms apart ...
SLIDE_FROM = 60  # ... from 60 px to its left (never beyond the block's left edge - 12 px)
SHAKE_TEXT_MS = 600  # shake_text: the block jitters for the first 600 ms, decaying ...
SHAKE_TEXT_X = 18  # ... by up to 18 px sideways (13 Hz) ...
SHAKE_TEXT_Y = 14  # ... and 14 px up and down (17 Hz)
COLOR_SHIFT_PERIOD_S = 1.6  # color_shift: white -> accent -> white once every 1.6 s
# color_shift and karaoke draw every word twice: longer lines are drawn as fade (a warning).
TWO_LAYER_MAX_WORDS = 14
TWO_LAYER_ANIMATIONS = ("color_shift", "karaoke")
WORD_ANIMATIONS = ("wave", "bounce", "slide_in", "shake_text", *TWO_LAYER_ANIMATIONS)
# slam: the words come in chunks of at most SLAM_CHUNK_MAX, each chunk punches in from up to
# SLAM_FROM times its size about its own centre (less where its block / the safe zone leaves no
# room: `slam_peak`) and settles in SLAM_MS with a small overshoot (SLAM_BACK); the chunks follow
# one another within at most SLAM_REVEAL_MAX_MS (or half the overlay).
SLAM_FROM = 1.3
SLAM_MS = 130
SLAM_BACK = 1.6
SLAM_CHUNK_MAX = 3
SLAM_REVEAL_MAX_MS = 900
# marker: a block of ACCENT_COLOR wipes left to right behind the phrase in MARKER_STEPS stepped
# boxes (a drawbox has no time variable) over MARKER_MS, starting MARKER_DELAY_MS after the overlay
# (both shortened on a short overlay); it reaches MARKER_PAD px past the phrase's words, and the
# words on it turn from white to MARKER_INK when the wipe is done.
MARKER_STEPS = 5
MARKER_MS = 200
MARKER_DELAY_MS = 250
MARKER_PAD = 6
MARKER_INK = "0x1B1B1B"
# punch: the hook (`hook_primary` at 0 ms) starts up to HOOK_PUNCH_FROM times its size, expo-out
# to its own size in HOOK_PUNCH_MS, then a HOOK_PUNCH_SETTLE dip over HOOK_PUNCH_SETTLE_MS. Its
# text is wrapped HOOK_PUNCH_WRAP times narrower than the safe zone so the block has room to grow;
# the peak is what fits (never above HOOK_PUNCH_FROM); below HOOK_PUNCH_MIN it is drawn as `pop`.
# The first clip's picture is pulled back from PULL_FROM times to 1 in PULL_MS meanwhile.
HOOK_PUNCH_FROM = 2.7
HOOK_PUNCH_MS = 600
HOOK_PUNCH_WRAP = 1.6
HOOK_PUNCH_MIN = 1.25
HOOK_PUNCH_SETTLE = 0.03
HOOK_PUNCH_SETTLE_MS = 200
PULL_FROM = 1.24
PULL_MS = 600
# numeral (`VideoClip.numeral`, a big digit over the first 1.2 s of a Top 3 item): its own
# transparent canvas exactly the size of the safe zone (so no glyph can leave it), a digit of up to
# NUMERAL_FONT px (less for a font with wide digits) that shrinks from NUMERAL_FROM times its size
# in NUMERAL_SHRINK_MS (ease-out cubic), fades in over NUMERAL_FADE_IN_MS and out over the last
# NUMERAL_FADE_OUT_MS of its NUMERAL_LIFE_MS, and sharpens in two blur stages (from ms, to ms,
# sigma at the reference size). A numeral that would live under NUMERAL_MIN_LIFE_MS is not drawn.
NUMERAL_FROM = 1.48
NUMERAL_SHRINK_MS = 880
NUMERAL_FADE_IN_MS = 180
NUMERAL_FADE_OUT_MS = 320
NUMERAL_FONT = 900
NUMERAL_BORDER = 8
NUMERAL_MIN_LIFE_MS = 500
NUMERAL_BLUR = ((0, 120, 14.0), (120, 260, 6.0))
ZOOM_GAIN = 0.15  # zoom_in/zoom_out/push_in: 100% <-> 115% (owner: 10% was hard to see)
FOCUS_ZOOM_GAIN = 0.3  # the same zooms with a focus: 100% <-> 130%, so the frame travels further
CARD_FADE_MS = 300  # the end card fades in over its first 300 ms, from its own colour (not black)
PUSH_IN_MS = 600  # push_in reaches 115% after 600 ms, then holds
SPOTLIGHT_ANGLE = "PI/3"  # vignette strength: dark edges, a bright circle around the focus
PAN_ZOOM = 1.3  # pans: a window 1/1.3 of the frame travels across the room that leaves
SWING_DEGREES = 4.0  # swing: the picture tilts +-4 degrees, one slow sway per clip
FREEZE_PUSH_ZOOM = 1.3  # freeze_push: the held frame pushes in to 130% (gain 0.3)
# freeze_push holds the frame at the start of the clip's last FREEZE_SHARE (at most FREEZE_MAX_MS)
# and pushes in over that tail; a clip whose tail would be under FREEZE_MIN_MS (shorter than
# 800 ms) is drawn as push_in.
FREEZE_MAX_MS = 1_400
FREEZE_SHARE = 0.6
FREEZE_MIN_MS = 480
SWING_SCALE = 1.132  # enlarges the picture so no corner shows at 4 degrees on a 9:16 frame
SHAKE_MS = 700  # shake: only the first 700 ms move
# speed_ramp: 2x, then 0.5x for the slow part (RAMP_SLOW_SHARE of the clip, 0.8-1.2 s of picture),
# then 1x; the frames read equal the frames written, so a clip under RAMP_MIN_MS has no room.
RAMP_MIN_MS = 1_200
RAMP_SLOW_MIN_MS = 800
RAMP_SLOW_MAX_MS = 1_200
RAMP_SLOW_SHARE = 0.3
# `minterpolate` writes a few frames fewer than twice the frames it reads (measured: 3 fewer with
# FFmpeg 9 at 2x); the slow part is padded with its last frame and cut back to exactly 2s frames.
RAMP_PAD_FRAMES = 8
# boomerang: a part of BOOMERANG_SHARE of the clip plays forward, back, forward; `reverse` keeps
# its frames in memory, so that part is at most BOOMERANG_MAX_REVERSE_MS long.
BOOMERANG_MIN_MS = 900
BOOMERANG_MAX_REVERSE_MS = 1_500
BOOMERANG_SHARE = 0.22
BOOMERANG_MIN_FRAMES = 4
# rack_focus: very soft at the start, in focus after RACK_SECONDS: a chain of RACK_STEPS `gblur`,
# each with a window of frames and a fixed sigma (RACK_SIGMA at 1080 px wide, eased out), and a
# RACK_ZOOM breathing zoom that settles RACK_ZOOM_EXTRA_S after the focus. (The spike blurred a
# 576 px frame with sigma 36 and scaled it up: 67 px at 1080, the look the owner approved.)
RACK_MIN_MS = 1_000
RACK_STEPS = 11
RACK_SECONDS = 0.73
RACK_SIGMA = 67.0
RACK_ZOOM = 1.06
RACK_ZOOM_EXTRA_S = 0.2
# letterbox: two black bars, each half the frame, start LETTERBOX_OPEN open (the picture shows
# through that share of the height, so each bar covers (1 - LETTERBOX_OPEN) / 2 = 28 % of the
# frame: under the 30 % the QC calls a black edge; a first frame with a black half was K4's V3
# fault; 20 % bars read as a thin rule, Neon K4). They hold LETTERBOX_HOLD_MS, then slide off in
# LETTERBOX_MS (ease-out cubic). The whole motion is 0.95 s, under LETTERBOX_MIN_MS.
LETTERBOX_MIN_MS = 1_000
LETTERBOX_OPEN = 0.44
LETTERBOX_HOLD_MS = 100
LETTERBOX_MS = 850
# shutter: SHUTTER_LIVE_MS of the clip plays, then its picture freezes for SHUTTER_HOLD_MS (white
# flash on the first held frames, push SHUTTER_ZOOM -> 1 over SHUTTER_PUSH_MS, white photo
# border) and the clip plays on from the next frame, cut back to its length.
SHUTTER_MIN_MS = 1_200
SHUTTER_LIVE_MS = 350
SHUTTER_HOLD_MS = 650
SHUTTER_PUSH_MS = 250
SHUTTER_ZOOM = 1.05
SHUTTER_BORDER = 28  # px at 1080 wide
SHUTTER_FLASH = (1.0, 1.0, 0.7, 0.4, 0.18)  # white opacity of the first held frames
SHUTTER_BORDER_FROM = 2  # the border shows from the third held frame
SHAKE_ZOOM = 1.07  # room for the shake offsets (the offsets below are 3% and 2% of the frame)
BW_REVEAL_S = 1.4  # bw_reveal: grey -> colour over at most 1.4 s (less on a clip shorter than that)
# warm_bloom (the light parts of the dish glow warm): luma above BLOOM_THRESHOLD (soft knee, gain
# BLOOM_GAIN) is desaturated to BLOOM_SATURATION, blurred on a copy BLOOM_SMALL/REF_WIDTH of the
# frame (sigma BLOOM_SIGMA there), lifted by BLOOM_BOOST, tinted warm and screen-blended back at
# BLOOM_STRENGTH, fading in from 0.2 s over at most BLOOM_FADE_S (spike v2, tools/spikes).
BLOOM_THRESHOLD = 95
BLOOM_GAIN = 2.4
BLOOM_SATURATION = 0.5
BLOOM_SIGMA = 22
BLOOM_BOOST = 1.4
BLOOM_STRENGTH = 0.9
BLOOM_SMALL = 288  # the glow is blurred on a frame this wide when the picture is REF_WIDTH wide
BLOOM_FADE_S = 1.0
# A bright scene has little left to glow: the screen blend pushes a steel bench or a white
# tablecloth to near white and the dish disappears in the haze (T9, measured on the keyframes of
# the live library: ordinary dish scenes have mean luma 85-145, the washed-out ones 175 and up).
# So the strength (the blend's opacity) is BLOOM_STRENGTH up to a scene mean luma of
# BLOOM_FULL_LUMA, then falls linearly to 0 at BLOOM_ZERO_LUMA. A strength of BLOOM_MIN_STRENGTH
# or less is not worth the filters: the clip is drawn without the look. More than
# BLOOM_SKIP_CLIPPED_SHARE of the pixels clipped white drops the look whatever the luma.
BLOOM_FULL_LUMA = 100.0
BLOOM_ZERO_LUMA = 160.0
BLOOM_MIN_STRENGTH = 0.15
BLOOM_SKIP_CLIPPED_SHARE = 0.25
# Finish grade (`render_finish_grade`, spike v2 "sharpen + gloss", tools/spikes/neon_effects.py):
# the clip is scaled with lanczos, luma-only unsharp 5x5 (crisp detail), an S-curve in YUV whose
# slope drops to FINISH_SHOULDER_SLOPE above luma FINISH_SHOULDER (white bowls and noodles end near
# 218 instead of clipping at 235), a warm tint (U-2, V+2) and saturation FINISH_SATURATION. All
# YUV: no RGB round trip. FINISH_CLARITY adds a wide 13x13 unsharp (local contrast) - off: it costs
# render time (measured, STATUS-dot4-T6).
FINISH_SHOULDER = 176
FINISH_SHOULDER_SLOPE = 0.72
FINISH_CURVE = 11.0
FINISH_SATURATION = 1.22
FINISH_CLARITY = False
# (MIN_SOFT_OVERLAP_MS lives in rendering/threejs/feasibility.py, shared with the 3D suggestions)
# Scene boundaries are measured on a 24 fps proxy but the sources run at 30 fps (some ~36), so a
# recorded boundary can be a fraction of a frame away from the real cut and a clip that reads up
# to it can show one frame of the neighbouring shot. The first and last 67 ms (two frames at
# 30 fps, more than one proxy frame) of a scene are never read: the first/last readable frame is
# held instead. No guard where there is no neighbour (a scene starting at 0, or ending with the
# file).
SCENE_EDGE_GUARD_MS = 67
# A guarded window smaller than this (a scene barely longer than two guards: bad data) is left
# unguarded rather than turned into a zero-length read.
MIN_GUARDED_READ_MS = 100


class RenderQuality(StrEnum):
    PREVIEW = "preview"  # low resolution, quick look + technical QC
    REVIEW = "review"  # 1080x1920 for the human reviewer


@dataclass(frozen=True)
class RenderProfile:
    quality: RenderQuality
    width: int
    height: int
    crf: int
    preset: str
    audio_bitrate: str

    @property
    def scale(self) -> float:
        return self.height / REF_HEIGHT


def profile_for(quality: RenderQuality, settings: Settings) -> RenderProfile:
    if quality is RenderQuality.PREVIEW:
        return RenderProfile(quality, 540, 960, 30, "veryfast", "96k")
    return RenderProfile(quality, 1080, 1920, 20, settings.render_preset, "160k")


class FilterGraphError(VianError):
    """The plan cannot be turned into a command (missing asset, no font...)."""


@dataclass(frozen=True)
class ClipAsset:
    source: Path
    has_audio: bool
    # The furthest source position (ms) the scene may be read to: its end less the edge guard,
    # never past the file (`scene_read_bounds`). A soft transition overlaps at most what is left
    # after source_out (`effective_overlaps`); a clip that would end later holds its last
    # readable frame. None: unknown, so a soft transition keeps its planned overlap and holds
    # the clip's last frame for the part the source may not have.
    readable_until_ms: int | None = None
    # The first source position (ms) the scene may be read from: its start plus the edge guard.
    # A clip that would start earlier starts here and holds its first frame. None: unknown.
    readable_from_ms: int | None = None
    # How bright the scene is (its keyframes): mean luma 0-255 and the share of pixels clipped
    # white. warm_bloom fades with the luma and is dropped past BLOOM_SKIP_CLIPPED_SHARE (see
    # `bloom_strength`). None: unknown (only measured for a scene that has a warm_bloom clip), so
    # the bloom keeps its full strength.
    mean_luma: float | None = None
    clipped_share: float | None = None


@dataclass(frozen=True)
class VoiceoverAsset:
    path: Path
    duration_ms: int


@dataclass(frozen=True)
class MusicInput:
    path: Path
    duration_ms: int


@dataclass(frozen=True)
class RenderAssets:
    clips: Mapping[str, ClipAsset]
    voiceover: VoiceoverAsset | None = None
    music: MusicInput | None = None
    font: Path | None = None
    end_card: EndCardContent | None = None
    # The text that is already burned into a scene (`Scene.ocr`, as boxes in the 1080x1920 frame,
    # `rendering/source_text.py`), per scene id. Used only with `render_text_looks`; none = unknown.
    source_text: Mapping[str, tuple[SourceBox, ...]] = field(default_factory=dict)
    # Where the dish is in a scene, as a fraction (x, y) of the frame (`Scene.regions`
    # `dish_center`), per scene id. Used only with `render_text_looks`; none = unknown (the
    # clip's own `focus` is used then).
    dish_focus: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    # R3: what a scene's regions say text must keep off, in the frame (`region_avoid.FrameRegions`:
    # dishes and faces, padded), per scene id. Used only with `render_text_looks`; none = unknown.
    region_avoid: Mapping[str, FrameRegions] = field(default_factory=dict)
    # R3: where steam rises in a scene (`regions.steam_anchor`: the pot's mouth or the dish), per
    # scene id. Used only with `render_region_focus`; none = the clip's focus, else the default.
    steam_focus: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    # Scenes with a pot or wok the lid detector could not vouch for (`Scene.regions`,
    # `intelligence.regions.needs_lid_time`): their clips draw steam only after a person gave the
    # moment the lid comes off (`VideoClip.steam_open_ms`). Empty = no such rule.
    lid_time_scenes: frozenset[str] = frozenset()
    # 3D (task J2, only read with `render_threejs` on): the layers the service rendered for the
    # clips' `transition_3d` / `overlay_3d` (rendering/threejs/graph.py), and per scene what its
    # regions say for the overlays (fire, where steam may rise). Empty: no 3D anywhere.
    threejs: tuple[ThreeJsLayer, ...] = ()
    scene_cues: Mapping[str, SceneCues] = field(default_factory=dict)
    # Per scene id, why its source may not carry a 3D site (not BT.709 limited: threejs/graph.py
    # `color_issue`); such a scene gets no 3D transition, overlay or carousel card. Empty: all fit.
    color_off: Mapping[str, str] = field(default_factory=dict)
    # The scenes with text burned into the picture (`Scene.ocr` holds text): no swirl into or out
    # of them (it smears the letters into stripes, J2-fix c). Only filled with `render_threejs` on.
    ocr_scenes: frozenset[str] = frozenset()
    # Per clip index, how much the picture moves over its steam window (scene_motion
    # camera_motion), measured only for a clip with steam (2D or steam3) whose scene has regions:
    # over STEAM_MAX_CAMERA_MOTION it gets no steam (J2-fix round 3). Empty: not measured (as
    # before).
    steam_motion: Mapping[int, float] = field(default_factory=dict)


@dataclass(frozen=True)
class StagedFile:
    """A file the command reads from its working directory: text to write or a file to copy."""

    name: str
    text: str | None = None
    copy_from: Path | None = None
    data: bytes | None = None  # a picture the builder drew itself (the checklist's pictures)


@dataclass(frozen=True)
class FfmpegPlan:
    argv: tuple[str, ...]
    output: Path
    staged: tuple[StagedFile, ...]
    filter_graph: str
    expected_duration_ms: int
    time_points: tuple[int, ...]  # middle of every clip of the script (storyboard frames;
    # editorial QC judges the script only, so never the end card)
    layouts: tuple[TextLayout, ...]
    warnings: tuple[str, ...]
    has_voiceover: bool
    has_music: bool
    ducking: bool
    end_card_ms: int = 0


@dataclass(frozen=True)
class _LookLayer:
    """A text overlay drawn as a look: its picture, its motion and its time on screen."""

    index: int  # the overlay
    look: LookText
    motion: str  # a LOOK_MOTIONS value, or the name of a look's own motion (look_motion)
    start_ms: int
    end_ms: int
    wipe: Wipe | None = None  # a geq wipe that reveals the picture (looks 11, 14, 23, 25)
    shine: Shine | None = None  # a geq sheen across it (looks 20, 31)
    pieces: tuple[LookPiece, ...] = ()  # words, letters or parts that move one by one


@dataclass(frozen=True)
class _TurnedText:
    """A plain overlay turned by its placement (the layer path): its staged lines, its block,
    its motion (a TURNED_MOTIONS value) and its time on screen."""

    index: int  # the overlay
    file_name: str
    layout: TextLayout
    motion: str
    start_ms: int
    end_ms: int


def _turned_size(width: int, height: int, degrees: float) -> tuple[int, int]:
    """The even canvas a `width` x `height` picture fits in once turned by `degrees`."""
    radians = math.radians(abs(degrees))
    sin, cos = math.sin(radians), math.cos(radians)
    turned_w = math.ceil(width * cos + height * sin)
    turned_h = math.ceil(width * sin + height * cos)
    return turned_w + turned_w % 2, turned_h + turned_h % 2


@dataclass(frozen=True)
class _StickerPlan:
    """A sticker the renderer draws: where (the centre, reference px), when, which picture."""

    clip: int
    name: str
    path: Path
    centre: tuple[float, float]
    timing: StickerTiming
    tilt: float
    # a placed sticker (`VideoClip.placements`): its size times STICKER_SIZE; its own tilt may be
    # bigger than the usual one, so its canvas is sized for it (`placed`)
    size: float = 1.0
    placed: bool = False


def _numeral_window(clip: VideoClip, body_ms: int) -> tuple[int, int] | None:
    """`(on_ms, off_ms)` of a clip's big numeral, or None when it is not drawn (no numeral, a
    value outside 1-9, a clip that is not single-layout, or under NUMERAL_MIN_LIFE_MS left)."""
    digit = clip.numeral
    if digit is None or clip.layout != "single" or not 1 <= digit <= 9:
        return None
    life = min(NUMERAL_LIFE_MS, body_ms - clip.timeline_in_ms)
    if life < NUMERAL_MIN_LIFE_MS:
        return None
    return clip.timeline_in_ms, clip.timeline_in_ms + life


def _glass_reach(tag: GlassTagPlan) -> Rect:
    """Everything the tag covers while it moves: its box and the way it slides in, widened like a
    text box (the text animations reach a little outside theirs)."""
    rect = tag.rect
    return widened(rect.x - GLASS_SLIDE, rect.y, rect.w + GLASS_SLIDE, rect.h)


# Timeline transition -> FFmpeg xfade transition (the clip overlaps the next one). `cut` and
# `match_cut` are hard cuts (concat).
XFADE_TRANSITIONS: dict[str, str] = {
    "dissolve": "fade",
    "fade_black": "fadeblack",
    "slide": "slideleft",
    "zoom": "zoomin",
    "slide_right": "slideright",
    "slide_up": "slideup",
    "slide_down": "slidedown",
    "wipe_left": "wipeleft",
    "wipe_right": "wiperight",
    "circle_open": "circleopen",
    "circle_close": "circleclose",
    "fade_white": "fadewhite",
    "blur": "hblur",
    "radial": "radial",
    "pixelize": "pixelize",
}


class CustomBuilder(Protocol):
    """Builds a custom transition's effect: `[ta]` (A's last `lead + overlap` frames, its last
    frame held `settle` more) and `[tb]` (B's first frame held `lead` times, then B's first
    `overlap + settle` frames), both `lead + overlap + settle` frames of `width`x`height` yuv420p
    at `fps`, into `[out]` of as many frames. Returns filter chains joined by `;`; every label of
    its own must start with `out` (`f"{out}_w"`...), so two transitions never share one. Numbers
    and fixed filter names only: no text, no file."""

    def __call__(
        self,
        *,
        ta: str,
        tb: str,
        out: str,
        lead: int,
        overlap: int,
        settle: int,
        width: int,
        height: int,
        fps: int,
    ) -> str: ...


@dataclass(frozen=True)
class CustomTransition:
    """A transition drawn by a filter chain of its own instead of an `xfade` (`CUSTOM_TRANSITIONS`).

    It replaces the window an xfade with the same overlap N would take, widened by a lead-in L
    (A already moves) before and a settle S (B still moves) after, all inside the clips' own time:
    A -> split -> [A before: all but its last L+N frames] -----------------------------+
            +-> [ta: A's last L+N frames, last frame held S times] --+                 concat
    B -> split -> [tb: B's first frame held L times, B's first N+S] --+-> builder -> [t] +
            +-> [B after: from frame N+S on] ---------------------------------------+
    A before + t + B after = A + B - N: exactly the xfade's length, so every clip still starts at
    its planned time (text, voice-over, stickers, numerals untouched); the sound crossfades over N
    as with the xfade. `overlap_ms` caps N (instead of `render_dissolve_ms`; still at most half of
    either clip); under `min_overlap_ms` of footage, or without room for L/S in the clips, the
    boundary is drawn as `fallback_xfade` (an FFmpeg xfade name) with the ordinary overlap."""

    overlap_ms: int
    lead_ms: int
    settle_ms: int
    min_overlap_ms: int
    fallback_xfade: str
    builder: CustomBuilder


# Timeline transition -> its custom transition (none of them is in `XFADE_TRANSITIONS`): the seven
# CGI ones of rendering/cgi_transitions.py (whip, zoom_through, flash_hit, spin, cube_flip,
# light_leak, lens_warp).
CUSTOM_TRANSITIONS: dict[str, CustomTransition] = {
    name: CustomTransition(**spec._asdict()) for name, spec in CGI_TRANSITIONS.items()
}


def _drawn_elsewhere(**_: object) -> str:
    """A 3D transition is a rendered file (`transition_chains`), never a filter chain."""
    raise FilterGraphError("a 3D transition is read from its rendered file")


# J2-fix (a): what a text moved past a 3D swap must still have on screen to be read
TEXT_MS_PER_WORD = 300
TEXT_MIN_READ_MS = 1000

# `VideoClip.transition_3d` -> the window it is rendered over (`transition_joins` overrides; only
# with `render_threejs` on and its layer rendered). Its fallback is never drawn: a 3D site without
# room is left out before it is rendered and the clip's own `transition_out` is drawn.
THREEJS_TRANSITIONS: dict[str, CustomTransition] = {
    name: CustomTransition(
        overlap_ms=t.overlap_ms,
        lead_ms=t.lead_ms,
        settle_ms=t.settle_ms,
        min_overlap_ms=t.min_overlap_ms,
        fallback_xfade="fade",
        builder=_drawn_elsewhere,
    )
    for name, t in TRANSITION_TIMING.items()
}

# A graph longer than this goes to FFmpeg in a file (`-/filter_complex graph.txt`, read from the
# working directory) instead of on the command line, which Windows caps at 32 767 characters for
# the whole command (the input paths take the rest). Shorter graphs keep `-filter_complex`.
FILTER_GRAPH_FILE_MIN_CHARS = 16_000
FILTER_GRAPH_FILE = "graph.txt"


# `Settings.render_long_dissolve_ms`: the default the helpers use when they are not given it
DEFAULT_LONG_DISSOLVE_MS: int = Settings.model_fields["render_long_dissolve_ms"].default
LONG_DISSOLVE = "dissolve"  # the one xfade kind that is drawn long
LONG_DISSOLVE_SHARE = 3  # at most 1/3 of the shorter clip


def xfade_cap_ms(
    transition: str,
    dissolve_ms: int,
    long_dissolve_ms: int,
    a_ms: int,
    b_ms: int,
) -> int:
    """The cap on the overlap of an xfade `transition` between clips of `a_ms` and `b_ms`
    (`planned_overlap_ms` then halves it for either clip). Every kind but `dissolve`:
    `dissolve_ms`. A dissolve: `long_dissolve_ms`, at most a third of the shorter clip; when
    that leaves less than `dissolve_ms` (or `long_dissolve_ms` itself, if smaller), the ordinary
    `dissolve_ms`, as before the long dissolve."""
    if transition != LONG_DISSOLVE:
        return dissolve_ms
    cap = min(long_dissolve_ms, min(a_ms, b_ms) // LONG_DISSOLVE_SHARE)
    return cap if cap >= min(dissolve_ms, long_dissolve_ms) else dissolve_ms


@dataclass(frozen=True)
class TransitionJoin:
    """How a clip is joined to the NEXT one: `overlap_ms` 0 is a hard cut; else the xfade
    `xfade`, or with `custom` that transition over `lead` + `frames` (the overlap) + `settle`
    frames. `warning`: a custom transition drawn as its fallback (or cut) instead."""

    overlap_ms: int = 0
    xfade: str = "fade"
    custom: CustomTransition | None = None
    lead: int = 0
    frames: int = 0
    settle: int = 0
    warning: str | None = None


def _frames(ms: int, fps: int) -> int:
    """Whole frames in `ms` at `fps` (nearest)."""
    return (ms * fps + 500) // 1000


_frame_ms = frame_ms


def _seconds(ms: int) -> str:
    return f"{ms / 1000:.3f}"


def _num(value: float) -> str:
    """A number for an expression: no trailing zeros, no exponent."""
    return f"{value:.3f}".rstrip("0").rstrip(".") or "0"


def _stagger(count: int, step_ms: int, motion_ms: int, span_ms: int) -> int:
    """Gap between words that start one after another: `step_ms`, shortened so the last word
    finishes within half the overlay when it is short (a one-word line has none)."""
    if count < 2:
        return 0
    return min(step_ms, max(0, span_ms // 2 - motion_ms) // (count - 1))


def _block_box(layout: TextLayout, scale: float, start: int, end: int) -> str:
    """The one fixed box behind a per-word animated text block (at the laid-out block)."""
    return (
        f"drawbox=x={round(layout.left * scale)}:y={round(layout.top * scale)}:"
        f"w={round(layout.width * scale)}:h={round(layout.height * scale)}:"
        f"color=black@{_num(BLOCK_BOX_ALPHA)}:t=fill:"
        f"enable='between(t,{_seconds(start)},{_seconds(end)})'"
    )


def _hug_rect(
    layout: TextLayout,
    boxes: Sequence[WordBox],
    measure: TextMeasure,
    shown: Sequence[int],
    block: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    """The rectangle (left, top, right, bottom) around the words `shown`: their padding BOX_PADDING
    around them, from the block's top down to the last line shown, never beyond the block; with
    every word shown it is the block itself."""
    if len(shown) == len(boxes):
        return block
    line = round(layout.font_size * LINE_HEIGHT)
    left = max(block[0], min(boxes[i].x for i in shown) - BOX_PADDING)
    right = min(
        block[2],
        max(boxes[i].x + measure.width(boxes[i].text, layout.font_size) for i in shown)
        + BOX_PADDING,
    )
    bottom = min(
        block[3], layout.top + 2 * BOX_PADDING + (max(boxes[i].line for i in shown) + 1) * line
    )
    return left, block[1], right, bottom


def _block_of(layout: TextLayout) -> tuple[float, float, float, float]:
    return (
        layout.left,
        layout.top,
        layout.left + layout.width,
        layout.top + layout.height,
    )


def _box_filter(
    rect: tuple[float, float, float, float], scale: float, alpha: float, window: str
) -> str:
    left, top, right, bottom = rect
    return (
        f"drawbox=x={round(left * scale)}:y={round(top * scale)}:"
        f"w={max(1, round((right - left) * scale))}:h={max(1, round((bottom - top) * scale))}:"
        f"color=black@{_num(alpha)}:t=fill:enable='{window}'"
    )


def _reveal_box(
    layout: TextLayout,
    boxes: Sequence[WordBox],
    measure: TextMeasure,
    appears: Sequence[int],
    scale: float,
    end: int,
    swell: Sequence[float] | None = None,
) -> list[str]:
    """The box behind a text whose words come in one after another, kept in step with them
    (typewriter, slam).

    `appears[n]` is the time word n is first drawn. The box is the block's own box (the one
    fixed `_block_box`) only once every word is on; before that it is the rectangle around the
    words on screen (`_hug_rect`) and it grows as the next word comes, so no dark box waits empty
    for its text. The boxes' windows follow one another (never overlap), so their alpha never
    stacks; the last one lasts to `end`.

    `swell[n]` (slam) is the factor the word starts at: for SLAM_MS after it appears the box is
    that rectangle scaled by it about its centre (clamped to the block) with the word, so a word
    punching in over its box edge is still on its box."""
    first = min(appears)
    if first >= end:
        return []
    marks = {a for a in appears if a < end}
    if swell is not None:
        for a in appears:
            marks |= {m for m in (a + SLAM_MS // 3, a + 2 * SLAM_MS // 3, a + SLAM_MS) if m < end}
    times = sorted(marks)
    block = _block_of(layout)
    drawn: list[str] = []
    for number, at in enumerate(times):
        stop = times[number + 1] if number + 1 < len(times) else None
        shown = [i for i, a in enumerate(appears) if a <= at]
        rect = _hug_rect(layout, boxes, measure, shown, block)
        if swell is not None:
            factor = 1.0
            for i in shown:
                since = at - appears[i]
                if since < SLAM_MS:
                    part = (
                        1.0 if since < SLAM_MS // 3 else 0.35 if since < 2 * SLAM_MS // 3 else 0.1
                    )
                    factor = max(factor, 1 + (swell[i] - 1) * part)
            if factor > 1:
                cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
                rect = (
                    max(block[0], cx - (cx - rect[0]) * factor),
                    max(block[1], cy - (cy - rect[1]) * factor),
                    min(block[2], cx + (rect[2] - cx) * factor),
                    min(block[3], cy + (rect[3] - cy) * factor),
                )
        window = (
            f"between(t,{_seconds(at)},{_seconds(end)})"
            if stop is None
            else f"gte(t,{_seconds(at)})*lt(t,{_seconds(stop)})"
        )
        drawn.append(_box_filter(rect, scale, BLOCK_BOX_ALPHA, window))
    return drawn


def _flow_box(
    layout: TextLayout,
    boxes: Sequence[WordBox],
    measure: TextMeasure,
    appears: Sequence[int],
    scale: float,
    end: int,
    *,
    ramp_ms: int,
    power: int,
    fps: int,
) -> list[str]:
    """The box of a text whose words fade in one after another (bounce, slide_in): it flows
    with them and is never smaller than what can be read.

    A word starts to move the box when its fade is BOX_OPEN of the way, early, and the box
    reaches the rectangle around the words so far by BOX_READABLE of the fade (ease-out of
    `power`, faster than the fade). Hard floor: at every moment the box holds the rectangle
    around every word whose fade has passed BOX_READABLE (`_hug_rect`: the words and their
    padding), whatever the ease says. A drawbox has no time variable, so the move is sampled
    once a frame (`fps`) in stepped `drawbox`es with windows that never overlap; a sample is
    drawn for its window's END, so a frame is never behind. The box's alpha follows the first
    word's fade up to BLOCK_BOX_ALPHA. Once every word has settled it is the block's own box
    to `end`."""
    open_ms = round(BOX_OPEN * ramp_ms)
    read_ms = max(open_ms + 1, round(BOX_READABLE * ramp_ms))
    span = read_ms - open_ms
    opens = [a + open_ms for a in appears]
    reads = [a + read_ms for a in appears]
    if opens[0] >= end:
        return []
    block = _block_of(layout)
    rects = [_hug_rect(layout, boxes, measure, range(n + 1), block) for n in range(len(boxes))]
    step = 1000 / fps
    settle = max(max(reads), appears[0] + ramp_ms)
    first = appears[0]

    def drawn_at(t: float) -> tuple[float, float, float, float]:
        values = list(rects[0])
        for n in range(1, len(boxes)):
            x = min(1.0, max(0.0, (t - opens[n]) / span))
            share = 1 - (1 - x) ** power
            for k in range(4):
                values[k] += (rects[n][k] - rects[n - 1][k]) * share
        due = [n for n in range(len(boxes)) if reads[n] <= t + 1]
        if due:  # the floor: never smaller than the words that can be read by then
            low = _hug_rect(layout, boxes, measure, due, block)
            values = [
                min(values[0], low[0]),
                min(values[1], low[1]),
                max(values[2], low[2]),
                max(values[3], low[3]),
            ]
        return values[0], values[1], values[2], values[3]

    out: list[str] = []
    at = math.floor(opens[0] / step) * step
    while at < end:
        nxt = at + step
        if at >= settle:  # every word has settled: the block's own box to the end
            out.append(
                _box_filter(
                    block,
                    scale,
                    BLOCK_BOX_ALPHA,
                    f"between(t,{_seconds(round(at))},{_seconds(end)})",
                )
            )
            break
        fade = min(1.0, max(0.0, (at - first) / ramp_ms)) if ramp_ms else 1.0
        alpha = round(BLOCK_BOX_ALPHA * fade, 3)
        if alpha > 0:
            window = f"gte(t,{_seconds(round(at))})*lt(t,{_seconds(round(nxt))})"
            out.append(_box_filter(drawn_at(nxt), scale, alpha, window))
        at = nxt
    return out


def _word_draw(
    name: str,
    size: int | str,
    colour: str,
    x: str,
    y: str,
    on: int,
    off: int,
    *,
    border: int,
    alpha: str = "",
) -> str:
    """One word's drawtext: text from its staged file (`expansion=none`), `x`/`y`/`alpha` as given
    (already quoted when they are expressions), a border of `border` px (none when 0)."""
    edge = f"borderw={border}:bordercolor=black@0.85:" if border else ""
    return (
        f"drawtext=fontfile={FONT_NAME}:textfile={name}:expansion=none:"
        f"fontsize={size}:fontcolor={colour}:{edge}"
        f"x={x}:y={y}:y_align=font:{alpha}"
        f"enable='between(t,{_seconds(on)},{_seconds(off)})'"
    )


def _window(left: str, right: str, top: str, bottom: str) -> str:
    """The filter that maps the source window `left`-`right` x `top`-`bottom` (expressions in
    W, H, on) onto the output frame: its corners, sampled sub-pixel per frame, same size."""
    return (
        f",perspective=x0='{left}':y0='{top}':x1='{right}':y1='{top}':"
        f"x2='{left}':y2='{bottom}':x3='{right}':y3='{bottom}':"
        "interpolation=cubic:eval=frame,setsar=1"
    )


def freeze_plan(duration_ms: int, fps: int) -> tuple[int, int] | None:
    """`(held_frame, push_frames)` of a freeze_push clip planned `duration_ms` long: the tail
    `d = min(FREEZE_MAX_MS, FREEZE_SHARE * duration)` is the push, the frame where it starts
    (frame `round((duration - d) * fps / 1000)` of the clip) is the one held, the push takes
    `round(d * fps / 1000)` frames. None when `d` is under FREEZE_MIN_MS (a clip under 800 ms)."""
    tail = min(FREEZE_MAX_MS, round(FREEZE_SHARE * duration_ms))
    if tail < FREEZE_MIN_MS:
        return None
    return round((duration_ms - tail) / 1000 * fps), round(tail * fps / 1000)


def ramp_plan(duration_ms: int, fps: int) -> int | None:
    """`s` of a speed_ramp clip planned `duration_ms` long: the slow part is `s` source frames
    stretched to `2s` (0.5x), the fast part `2s` frames squeezed to `s` (2x): `3s` frames in and
    out, so `3s` is at most the planned frames. The slow part shows RAMP_SLOW_SHARE of the clip,
    0.8-1.2 s. None under RAMP_MIN_MS."""
    if duration_ms < RAMP_MIN_MS:
        return None
    slow_ms = min(RAMP_SLOW_MAX_MS, max(RAMP_SLOW_MIN_MS, round(RAMP_SLOW_SHARE * duration_ms)))
    planned = round(duration_ms * fps / 1000)
    return max(1, min(round(slow_ms * fps / 2000), planned // 3))


def boomerang_plan(duration_ms: int, fps: int) -> tuple[int, int] | None:
    """`(before, swing)` of a boomerang clip planned `duration_ms` long: `before` frames play as
    they are, then a part of `swing` frames plays forward, backward (without its two turn
    frames, `swing - 2` frames) and forward again, centred in the slot; the rest follows. The
    swing is BOOMERANG_SHARE of the clip, at most BOOMERANG_MAX_REVERSE_MS. None under
    BOOMERANG_MIN_MS or where `before + 3 * swing - 2` would not fit the planned frames."""
    if duration_ms < BOOMERANG_MIN_MS:
        return None
    planned = round(duration_ms * fps / 1000)
    swing = min(
        round(BOOMERANG_MAX_REVERSE_MS * fps / 1000),
        max(BOOMERANG_MIN_FRAMES, round(BOOMERANG_SHARE * planned)),
    )
    before = max(1, (planned - (3 * swing - 2)) // 2)
    if before + 3 * swing - 2 > planned:
        return None
    return before, swing


def _ramp(slow: int, fps: int, index: int) -> str:
    """The speed_ramp chains (leading comma; the last filter is left for the caller's label). The
    first 2*slow frames of the clip's stream are played at 2x (every other frame), the next
    `slow` at 0.5x (blended to twice their length, padded/cut to exactly 2*slow frames), and the
    rest, up to the end of the stream (the overlap of a soft transition included), as it is.
    Pads `sr<index>x` hold only the clip's number and fixed letters."""
    name = f"sr{index}"
    fast_end, slow_end = 2 * slow, 3 * slow
    retime = f"setpts=N/({fps}*TB)"
    return (
        f",split=3[{name}a][{name}b][{name}c];"
        f"[{name}a]trim=end_frame={fast_end},select='not(mod(n,2))',{retime}[{name}f];"
        f"[{name}b]trim=start_frame={fast_end}:end_frame={slow_end},setpts=2*(PTS-STARTPTS),"
        f"minterpolate=fps={fps}:mi_mode=blend,tpad=stop_mode=clone:stop={RAMP_PAD_FRAMES},"
        f"trim=end_frame={2 * slow},{retime}[{name}s];"
        f"[{name}c]trim=start_frame={slow_end},{retime}[{name}r];"
        f"[{name}f][{name}s][{name}r]concat=n=3:v=1:a=0,fps={fps}"
    )


def _boomerang(plan: tuple[int, int], length_ms: int, fps: int, index: int) -> str:
    """The boomerang chains (leading comma; the last filter is left for the caller's label):
    `before` frames, the swing forward, the swing backward without its two turn frames, the swing
    forward again, then the rest of the stream; cut back to `length_ms` of frames, so the clip is
    exactly as long as before (the frames after the swing lag by 2*swing - 2 frames, they are never
    read past the stream). Pads `bm<index>x` hold only the clip's number and fixed letters."""
    before, swing = plan
    name = f"bm{index}"
    total = max(1, round(length_ms * fps / 1000))
    zero = "setpts=PTS-STARTPTS"
    return (
        f",split=3[{name}a][{name}b][{name}c];"
        f"[{name}a]trim=end_frame={before},{zero}[{name}p];"
        f"[{name}b]trim=start_frame={before}:end_frame={before + swing},{zero},"
        f"split=3[{name}f1][{name}r0][{name}f2];"
        f"[{name}r0]reverse,trim=start_frame=1:end_frame={swing - 1},{zero}[{name}v];"
        f"[{name}c]trim=start_frame={before + swing},{zero}[{name}t];"
        f"[{name}p][{name}f1][{name}v][{name}f2][{name}t]concat=n=5:v=1:a=0,"
        f"trim=end_frame={total},{zero},fps={fps}"
    )


TIME_MOTIONS = ("speed_ramp", "boomerang")  # the motions that re-time the clip's frames
# Motions of the first moments of a clip -> the shortest slot that has room for them.
INTRO_MIN_MS = {"rack_focus": RACK_MIN_MS, "letterbox": LETTERBOX_MIN_MS, "shutter": SHUTTER_MIN_MS}
# Motions that pause or re-time the picture, so the clip's own sound would no longer match it.
RETIMING_MOTIONS = (*TIME_MOTIONS, "shutter")


def rack_windows(fps: int) -> list[tuple[int, int]]:
    """The first and last frame (inclusive) of the blur window of each rack_focus step: the
    steps share `round(RACK_SECONDS * fps)` frames, consecutive, none empty."""
    total = round(RACK_SECONDS * fps)
    windows = []
    for step in range(RACK_STEPS):
        first = step * total // RACK_STEPS
        last = (step + 1) * total // RACK_STEPS - 1
        if first <= last:
            windows.append((first, last))
    return windows


def rack_sigma(step: int, width: int) -> float:
    """The sigma of rack_focus step `step` on a frame `width` px wide: RACK_SIGMA (at 1080 px)
    eased out, 0.65 at the last step."""
    left = 1 - (step + 0.5) / RACK_STEPS
    return RACK_SIGMA * width / 1080 * math.pow(left, 1.5)


def letterbox_hold_frames(fps: int) -> int:
    """The frames the letterbox bars stay at LETTERBOX_OPEN before they start to slide."""
    return round(LETTERBOX_HOLD_MS * fps / 1000)


def letterbox_frames(fps: int) -> int:
    """The frames the letterbox bars take to slide off, after the hold."""
    return max(1, round(LETTERBOX_MS * fps / 1000))


def shutter_plan(duration_ms: int, fps: int) -> tuple[int, int, int] | None:
    """`(live, hold, push)` frames of a shutter clip planned `duration_ms` long: `live` frames
    play, frame `live` is held for `hold` frames and pushes in over `push` of them. None under
    SHUTTER_MIN_MS."""
    if duration_ms < SHUTTER_MIN_MS:
        return None
    return (
        round(SHUTTER_LIVE_MS * fps / 1000),
        round(SHUTTER_HOLD_MS * fps / 1000),
        round(SHUTTER_PUSH_MS * fps / 1000),
    )


def _rack_blur(width: int, fps: int) -> str:
    """The rack_focus blur chain (leading comma): one `gblur` per step, enabled on its frames
    only (outside its window a gblur passes the frame through)."""
    return "".join(
        f",gblur=sigma={rack_sigma(step, width):.2f}:steps=3:enable='between(n,{first},{last})'"
        for step, (first, last) in enumerate(rack_windows(fps))
    )


def _letterbox(size: tuple[int, int], fps: int, index: int) -> str:
    """The letterbox chains (they start by closing the clip's chain with `[lb<index>p]`; the last
    filter is left for the caller's label): the picture, a black bar for the top and one for the
    bottom, each half the frame, both slid off by `overlay` (per-frame expression of the frame
    number): open for the hold, then an ease-out cubic slide. Pads `lb<index>x` hold the clip's
    number and fixed letters only."""
    width, height = size
    bar = height // 2
    hold = letterbox_hold_frames(fps)
    frames = letterbox_frames(fps)
    p = f"clip((n-{hold})/{frames},0,1)"
    eased = f"(1-(1-{p})*(1-{p})*(1-{p}))"
    e = f"({LETTERBOX_OPEN}+{1 - LETTERBOX_OPEN:g}*{eased})"
    name = f"lb{index}"
    # the bars are made for the frames they cover (+2 spare) and then the picture passes as it is
    window = "eval=frame:eof_action=pass"
    seconds = _seconds(round((hold + frames + 2) * 1000 / fps))
    black = f"color=c=black:s={width}x{bar}:r={fps}:d={seconds},format=yuv420p"
    return (
        f"[{name}p];{black}[{name}t];{black}[{name}b];"
        f"[{name}p][{name}t]overlay=x=0:y='-h*{e}':{window}[{name}o];"
        f"[{name}o][{name}b]overlay=x=0:y='H-h+h*{e}':{window},setsar=1"
    )


def _time_plan(clip: VideoClip, fps: int) -> object | None:
    """The plan of a re-timing motion for `clip` (None: the clip is too short for it)."""
    if clip.motion == "speed_ramp":
        return ramp_plan(clip.duration_ms, fps)
    return boomerang_plan(clip.duration_ms, fps)


def numeral_font_size(measure: TextMeasure, digit: int) -> int:
    """The font size of a numeral's digit: NUMERAL_FONT px, or less when the font's digit is so
    wide that the peak (NUMERAL_FROM times) would pass 96 % of the canvas (the safe zone width)."""
    box_width = REF_WIDTH - 2 * max(SAFE_ZONE.left, SAFE_ZONE.right)
    em_width = measure.width(str(digit), 1000) / 1000
    return min(NUMERAL_FONT, math.floor(0.96 * box_width / (NUMERAL_FROM * em_width)))


def numeral_ink_rect(measure: TextMeasure, digit: int) -> Rect:
    """Where a numeral's digit is at rest (reference px): centred on the canvas, its width the
    font's advance and its height about 0.72 em, widened by the border. Stickers keep clear of it
    while it is up."""
    size = numeral_font_size(measure, digit)
    width = measure.width(str(digit), size) + 2 * NUMERAL_BORDER
    height = 0.72 * size + 2 * NUMERAL_BORDER
    centre_x = REF_WIDTH / 2
    centre_y = SAFE_ZONE.top + (REF_HEIGHT - SAFE_ZONE.bottom - SAFE_ZONE.top) / 2
    return Rect(
        math.floor(centre_x - width / 2),
        math.floor(centre_y - height / 2),
        math.ceil(width),
        math.ceil(height),
    )


def _numeral_spot(
    measure: TextMeasure, digit: int, spot: Placement
) -> tuple[float, tuple[float, float]]:
    """(k, centre) of a placed numeral: its size factor (the placement's scale, less when the
    digit at its peak, turned, would not fit the safe zone) and its centre (reference px) moved
    into the safe zone."""
    ink = numeral_ink_rect(measure, digit)
    left, top, right, bottom = safe_bounds()
    peak_w, peak_h = turned_extent(ink.w * NUMERAL_FROM, ink.h * NUMERAL_FROM, spot.rotation)
    k = min(spot.scale, (right - left) / peak_w, (bottom - top) / peak_h)
    centre = clamp_centre(spot.x * REF_WIDTH, spot.y * REF_HEIGHT, peak_w * k, peak_h * k)
    return k, centre


def numeral_rect(measure: TextMeasure, clip: VideoClip) -> Rect:
    """Where the digit of `clip`'s numeral is at rest (reference px), placed or not: what text,
    stickers, tags and the checklist keep clear of while it is up."""
    assert clip.numeral is not None
    ink = numeral_ink_rect(measure, clip.numeral)
    spot = None if clip.placements is None else clip.placements.get("numeral")
    if spot is None:
        return ink
    k, (cx, cy) = _numeral_spot(measure, clip.numeral, spot)
    width, height = turned_extent(ink.w * k, ink.h * k, spot.rotation)
    return Rect(
        math.floor(cx - width / 2), math.floor(cy - height / 2), math.ceil(width), math.ceil(height)
    )


def hook_punch_zone(zone: SafeZone) -> SafeZone:
    """The safe zone a punched hook is WRAPPED in: the same top and bottom, the sides closed in
    so the text column is HOOK_PUNCH_WRAP times narrower than `zone`'s (room to grow sideways)."""
    margin = max(zone.left, zone.right)
    side = round((REF_WIDTH - (REF_WIDTH - 2 * margin) / HOOK_PUNCH_WRAP) / 2)
    return SafeZone(left=side, right=side, top=zone.top, bottom=zone.bottom)


def _is_hook_punch(overlay: TextOverlay) -> bool:
    # a placed hook is not centred on the frame, which the punch's maths assume: it is drawn as pop
    return (
        overlay.animation == "punch"
        and overlay.style == "hook_primary"
        and overlay.start_ms == 0
        and overlay.placement is None
    )


def _bloom(
    length_ms: int, size: tuple[int, int], index: int, strength: float = BLOOM_STRENGTH
) -> str:
    """The warm_bloom look as the end of one chain: it splits the picture, makes the glow from a
    shrunk copy and screen-blends it back, so the text goes on with a new chain (`;`) whose last
    filter is left for the caller's `[label]`. The pad names (`wb<index>x`...) are unique per
    clip (a clip has one look) and hold only fixed words and the clip's number.
    `strength` is the blend's opacity (a number)."""
    width, height = size
    small = f"{max(2, round(width * BLOOM_SMALL / REF_WIDTH))}:"
    small += f"{max(2, round(height * BLOOM_SMALL / REF_WIDTH))}"
    fade = min(BLOOM_FADE_S, 0.6 * length_ms / 1000)
    name = f"wb{index}"
    return (
        f",split=2[{name}x][{name}y];"
        f"[{name}y]scale={small}:flags=area,"
        f"lutyuv=y='clip((val-{BLOOM_THRESHOLD})*{BLOOM_GAIN},0,255)',"
        f"eq=saturation={BLOOM_SATURATION},gblur=sigma={BLOOM_SIGMA}:steps=2,"
        f"lutyuv=y='clip(val*{BLOOM_BOOST},0,255)',"
        f"colorchannelmixer=rr=1.0:gg=0.94:bb=0.80,scale={width}:{height}:flags=bicubic,"
        f"fade=t=in:st=0.2:d={fade:.3f},format=gbrp[{name}b];"
        f"[{name}x]format=gbrp[{name}g];"
        f"[{name}g][{name}b]blend=all_mode=screen:all_opacity={strength:g},"
        "colorbalance=rs=0.02:bs=-0.02:rm=0.015:bm=-0.015,format=yuv420p"
    )


def bloom_strength(asset: ClipAsset) -> float:
    """The opacity of warm_bloom's glow on this scene: BLOOM_STRENGTH on a dark enough scene,
    falling linearly to 0 between BLOOM_FULL_LUMA and BLOOM_ZERO_LUMA. 0.0: no bloom (too bright,
    or more than BLOOM_SKIP_CLIPPED_SHARE of the pixels clipped, or a strength of
    BLOOM_MIN_STRENGTH or less). Unknown brightness keeps the full strength."""
    if asset.clipped_share is not None and asset.clipped_share > BLOOM_SKIP_CLIPPED_SHARE:
        return 0.0
    if asset.mean_luma is None:
        return BLOOM_STRENGTH
    factor = (BLOOM_ZERO_LUMA - asset.mean_luma) / (BLOOM_ZERO_LUMA - BLOOM_FULL_LUMA)
    strength = round(BLOOM_STRENGTH * min(1.0, max(0.0, factor)), 3)
    return strength if strength > BLOOM_MIN_STRENGTH else 0.0


def _look(
    clip: VideoClip,
    length_ms: int,
    size: tuple[int, int] = (REF_WIDTH, REF_HEIGHT),
    index: int = 0,
    bloom: float = BLOOM_STRENGTH,
) -> str:
    """Filters (with a leading comma) for the clip's colour look; '' for `none`. Mild on
    purpose: food must stay truthful. `size` (the picture the look is on), `index` (the clip's
    number) and `bloom` (the glow's opacity) matter only to warm_bloom, the one look that is
    more than one filter."""
    if clip.look == "warm_bloom":
        return _bloom(length_ms, size, index, bloom)
    if clip.look == "warm":
        return (
            ",eq=saturation=1.22:contrast=1.08,colorbalance=rm=0.09:gm=0.02:bm=-0.08,format=yuv420p"
        )
    if clip.look == "vivid":
        return ",eq=saturation=1.35:contrast=1.1,format=yuv420p"
    if clip.look == "bw_reveal":  # black-and-white that blooms into colour in BW_REVEAL_S
        # (at most 60 % of the clip's length: a short clip still reaches full colour)
        ramp = min(BW_REVEAL_S, 0.6 * length_ms / 1000)
        return f",hue=s='min(1,t/{ramp:.3f})',format=yuv420p"
    if clip.look == "fade_in_color":  # 30 % saturation growing to 120 % over the clip
        return f",hue=s='0.3+0.9*min(1,t/{length_ms / 1000:.3f})',format=yuv420p"
    return ""


def finish_grade(clarity: bool = FINISH_CLARITY) -> str:
    """Filters (with a leading comma) that end every picture cell when `render_finish_grade` is on:
    sharpen, S-curve with a highlight shoulder, warm tint, saturation, yuv420p. Numbers and fixed
    filter names only."""
    curve = f"(val-{FINISH_CURVE}*sin(2*PI*(val-16)/219))"
    luma = (
        f"clip(if(gt({curve},{FINISH_SHOULDER}),"
        f"{FINISH_SHOULDER}+({curve}-{FINISH_SHOULDER})*{FINISH_SHOULDER_SLOPE},{curve}),16,235)"
    )
    wide = ",unsharp=lx=13:ly=13:la=0.5:cx=3:cy=3:ca=0.0" if clarity else ""
    return (
        f",unsharp=lx=5:ly=5:la=1.0:cx=3:cy=3:ca=0.0{wide},"
        f"lutyuv=y='{luma}':u='clip(val-2,16,240)':v='clip(val+2,16,240)',"
        f"eq=saturation={FINISH_SATURATION},format=yuv420p"
    )


def scene_read_bounds(
    start_ms: int,
    end_ms: int,
    file_end_ms: int | None,
    lead_black_ms: int = 0,
    tail_black_ms: int = 0,
) -> tuple[int, int]:
    """`(readable_from_ms, readable_until_ms)` of a scene recorded as `start_ms`-`end_ms` in a
    file `file_end_ms` long (the shortest length known for it; None: unknown).

    The scene loses its first and last `SCENE_EDGE_GUARD_MS` (a neighbouring shot may begin or
    end a fraction of a frame away from the recorded boundary), except where there is no
    neighbour: no start guard for a scene that starts at 0, no end guard for a scene that ends
    with the file (its end within one guard of `file_end_ms`, or past it). Never past the file.
    A scene too short to keep `MIN_GUARDED_READ_MS` after both guards is left unguarded.

    A scene that starts at 0 skips `lead_black_ms`, the black the file opens on, and one that ends
    with the file stops `tail_black_ms` before its end, where the file's black ending starts
    (`rendering/edge_black.py`): no neighbouring shot, but the file's own black frames."""
    ends_with_file = file_end_ms is not None and end_ms >= file_end_ms - SCENE_EDGE_GUARD_MS
    start = start_ms + (SCENE_EDGE_GUARD_MS if start_ms > 0 else max(0, lead_black_ms))
    end = end_ms - (0 if ends_with_file else SCENE_EDGE_GUARD_MS)
    if file_end_ms is not None:
        end = min(end, file_end_ms - (max(0, tail_black_ms) if ends_with_file else 0))
    if end - start < MIN_GUARDED_READ_MS:
        start, end = start_ms, end_ms if file_end_ms is None else min(end_ms, file_end_ms)
    return start, end


@dataclass(frozen=True)
class _Window:
    """What an input reads and how it fills the clip's slot: it starts at `seek_ms`, reads
    `read_ms`, and its first frame is held for `head_ms` before and its last for `tail_ms`
    after (`head_ms + read_ms + tail_ms` is the slot)."""

    seek_ms: int
    read_ms: int
    head_ms: int
    tail_ms: int


def _read_window(source_in_ms: int, planned_ms: int, extra_ms: int, asset: ClipAsset) -> _Window:
    """The window for the slot `planned_ms + extra_ms` that starts at `source_in_ms`: the planned
    part, plus as much of `extra_ms` (the overlap into the next clip) as the scene still has,
    clipped to `[readable_from_ms, readable_until_ms]`; what is missing is held. Unknown bounds
    clip nothing, an unknown end reads the planned part only (the extra is held)."""
    slot = planned_ms + extra_ms
    planned_end = source_in_ms + planned_ms
    until = asset.readable_until_ms
    if until is None:
        end = planned_end
    else:
        end = min(planned_end + extra_ms, until)
    start = source_in_ms
    if asset.readable_from_ms is not None:
        start = max(start, asset.readable_from_ms)
    if end - start < MIN_GUARDED_READ_MS:  # bounds that leave (almost) nothing: as without them
        start = source_in_ms
        end = planned_end + (0 if until is None else max(0, min(extra_ms, until - planned_end)))
    read = end - start
    head = start - source_in_ms
    return _Window(start, read, head, slot - head - read)


class JoinClip(Protocol):
    """What `transition_joins` reads of a clip (a `VideoClip`, or the plain stand-in the 3D
    suggestions build from a stored timeline: planning/suggest_3d.py)."""

    @property
    def scene_id(self) -> str: ...
    @property
    def source_in_ms(self) -> int: ...
    @property
    def duration_ms(self) -> int: ...
    @property
    def transition_out(self) -> str: ...


class ReadAsset(Protocol):
    @property
    def readable_until_ms(self) -> int | None: ...


def clip_overlaps(
    clips: Sequence[JoinClip],
    dissolve_ms: int,
    overrides: Mapping[int, CustomTransition] | None = None,
    long_dissolve_ms: int = DEFAULT_LONG_DISSOLVE_MS,
) -> list[int]:
    """PLANNED overlap of each clip with the NEXT one in ms (0 for a cut); the last clip has
    none: `dissolve_ms` for an xfade (a `dissolve`: `long_dissolve_ms`, at most a third of the
    shorter clip: `xfade_cap_ms`), the kind's `overlap_ms` for a custom transition, at most
    half of either clip. What is rendered may be shorter: `effective_overlaps`. `overrides`
    (clip -> transition, the 3D ones) replace the clip's own `transition_out`."""
    result: list[int] = []
    for index, clip in enumerate(clips[:-1]):
        custom = CUSTOM_TRANSITIONS.get(clip.transition_out)
        if overrides is not None and index in overrides:
            custom = overrides[index]
        if custom is not None or clip.transition_out in XFADE_TRANSITIONS:
            nxt = clips[index + 1]
            cap = (
                xfade_cap_ms(
                    clip.transition_out,
                    dissolve_ms,
                    long_dissolve_ms,
                    clip.duration_ms,
                    nxt.duration_ms,
                )
                if custom is None
                else custom.overlap_ms
            )
            result.append(planned_overlap_ms(cap, clip.duration_ms, nxt.duration_ms))
        else:
            result.append(0)
    result.append(0)
    return result


def transition_joins(
    clips: Sequence[JoinClip],
    dissolve_ms: int,
    assets: Mapping[str, ReadAsset],
    fps: int,
    overrides: Mapping[int, CustomTransition] | None = None,
    long_dissolve_ms: int = DEFAULT_LONG_DISSOLVE_MS,
) -> list[TransitionJoin]:
    """How each clip is RENDERED into the next one (`effective_overlaps` are their overlaps).
    `overrides` (clip -> custom transition: a 3D one) are drawn instead of `transition_out`.

    A `dissolve` is planned long (`xfade_cap_ms`: about 1 s, at most a third of the shorter clip),
    every other xfade at `dissolve_ms`; the clips still start at their planned times.
    An xfade: its planned overlap (`clip_overlaps`) at most the footage its scene has left after
    source_out (`shortened_overlap`). A custom transition: the same with its own cap, drawn as
    itself only when that leaves at least its `min_overlap_ms` and both clips have room: A's slot
    keeps a frame clear of the transition into it (N + S of a custom one before, N of an xfade)
    and of its lead-in L, B's slot one past N + S. Otherwise its `fallback_xfade` with the ordinary
    overlap (never longer than the planned one), or a hard cut, and a warning."""
    planned = clip_overlaps(clips, dissolve_ms, overrides, long_dissolve_ms)
    result: list[TransitionJoin] = []
    head = 0  # frames at the start of this clip's slot the transition into it takes
    for index, (clip, overlap) in enumerate(zip(clips, planned, strict=True)):
        until = assets[clip.scene_id].readable_until_ms
        left = None if until is None else until - (clip.source_in_ms + clip.duration_ms)
        custom = CUSTOM_TRANSITIONS.get(clip.transition_out) if index < len(clips) - 1 else None
        if overrides is not None and index in overrides and index < len(clips) - 1:
            custom = overrides[index]
        if custom is None:
            shown = shortened_overlap(overlap, left)
            join = TransitionJoin(shown, XFADE_TRANSITIONS.get(clip.transition_out, "fade"))
            if overlap and not shown and left is not None:  # a cut nobody planned: say so (T5)
                join = replace(
                    join,
                    warning=(
                        f"transition_no_footage: clip {index} {clip.transition_out}: "
                        f"{max(0, left)} ms of footage after source_out, it needs "
                        f"{overlap}; drawn as a hard cut"
                    ),
                )
        else:
            join = _custom_join(index, clip, clips[index + 1], custom, overlap, left, head, fps)
            if join.custom is None:
                nxt = clips[index + 1]
                fallback = min(dissolve_ms, overlap, clip.duration_ms // 2, nxt.duration_ms // 2)
                join = replace(join, overlap_ms=shortened_overlap(max(0, fallback), left))
                drawn = join.xfade if join.overlap_ms else "a hard cut"
                join = replace(join, warning=f"{join.warning}; drawn as {drawn}")
        head = join.frames + join.settle if join.custom else _frames(join.overlap_ms, fps)
        result.append(join)
    return result


def _custom_join(
    index: int,
    clip: JoinClip,
    nxt: JoinClip,
    custom: CustomTransition,
    planned: int,
    left: int | None,
    head: int,
    fps: int,
) -> TransitionJoin:
    """`clip` joined to `nxt` by `custom`, or (`custom` None) why it cannot be: the fallback
    xfade with a warning that lacks only how it is drawn (`transition_joins` adds it)."""
    room = custom_room(
        planned,
        left,
        lead_ms=custom.lead_ms,
        settle_ms=custom.settle_ms,
        min_overlap_ms=custom.min_overlap_ms,
        a_ms=clip.duration_ms,
        b_ms=nxt.duration_ms,
        head=head,
        fps=fps,
    )
    if room.reason is None:
        return TransitionJoin(
            room.overlap_ms, custom.fallback_xfade, custom, room.lead, room.frames, room.settle
        )
    return TransitionJoin(
        0,
        custom.fallback_xfade,
        warning=f"transition_simplified: clip {index} {clip.transition_out}: {room.reason}",
    )


def effective_overlaps(
    clips: Sequence[VideoClip],
    dissolve_ms: int,
    assets: Mapping[str, ClipAsset],
    fps: int = 30,
    long_dissolve_ms: int = DEFAULT_LONG_DISSOLVE_MS,
) -> list[int]:
    """The overlap each clip is RENDERED with: the planned one (`clip_overlaps`), at most the
    footage its scene has left after source_out, so the outgoing clip never holds a frame:
    - at least the planned overlap left: the planned overlap (unchanged);
    - less left: exactly what is left; under `MIN_SOFT_OVERLAP_MS`: 0, a hard cut;
    - unknown (`readable_until_ms` None): the planned overlap, its missing part held as before.
    A custom transition that cannot be drawn has its fallback's overlap (`transition_joins`).
    The planned timing never moves: only the outgoing clip is extended by less."""
    joins = transition_joins(clips, dissolve_ms, assets, fps, None, long_dissolve_ms)
    return [join.overlap_ms for join in joins]


@dataclass(frozen=True)
class PanelLabel:
    """Where one panel label is drawn; `layout` None: left out of the picture (`reason`)."""

    clip: int
    panel: int  # 0 = the clip's own (top) panel
    text: str
    layout: TextLayout | None
    reason: str = ""

    @property
    def path(self) -> str:
        base = f"tracks.video[{self.clip}]"
        return f"{base}.label" if self.panel == 0 else f"{base}.panels[{self.panel - 1}].label"

    @property
    def warning(self) -> str:
        return (
            f"the label {self.text!r} of panel {self.panel} of clip {self.clip} is left out of "
            f"the picture ({self.reason}); the dish name stays in the script"
        )


def _boxes_meet(a: TextLayout, b: TextLayout) -> bool:
    """Whether two text blocks touch (each as the box around it once turned)."""
    a_left, a_top, a_right, a_bottom = a.bounds
    b_left, b_top, b_right, b_bottom = b.bounds
    return a_top < b_bottom and b_top < a_bottom and a_left < b_right and b_left < a_right


def _drawn_look(overlay: TextOverlay, timeline: Timeline, looks: bool) -> LookText | None:
    """The look `overlay` is drawn as (`render_text_looks` on and a look that can be drawn), else
    None: drawn as plain text."""
    if not looks or overlay.look is None:
        return None
    drawn = look_text(overlay, timeline.font_pack or DEFAULT_FONT_PACK)
    return drawn if isinstance(drawn, LookText) else None


def text_windows_of(
    overlays: Sequence[TextOverlay],
    font_pack: str | None,
    body_ms: int,
    layouter: TextLayouter,
    looks: bool = False,
) -> list[tuple[int, int, TextLayout]]:
    """(on, off, box) of each of `overlays` (a script `body_ms` long): the box the renderer
    draws it in and the time it is on screen, clamped to the script. `looks`
    (`render_text_looks`): an overlay drawn as a look has its picture's box (`look_layout`). The
    3D suggestions place a logo with the same boxes (planning/suggest_3d.py)."""
    windows: list[tuple[int, int, TextLayout]] = []
    for o in overlays:
        box = text_box(o, font_pack or DEFAULT_FONT_PACK, looks, layouter)
        windows.append((min(o.start_ms, body_ms), min(o.end_ms, body_ms), box))
    return windows


def _text_windows(
    timeline: Timeline, layouter: TextLayouter, looks: bool = False
) -> list[tuple[int, int, TextLayout]]:
    """`text_windows_of` the timeline's own texts and length."""
    body = sum(clip.duration_ms for clip in timeline.tracks.video)
    return text_windows_of(timeline.tracks.text, timeline.font_pack, body, layouter, looks)


def place_logo(
    site: Site,
    clip_in_ms: int,
    windows: Sequence[tuple[int, int, TextLayout]],
    text_rows: Sequence[tuple[int, int]],
    fps: int,
) -> Site | str:
    """The logo site at the first height no text on screen with it meets (the `windows` of the
    texts the render draws, and the `text_rows` burned into the clip itself), or why there is
    none. `clip_in_ms`: where the site's clip starts on the script's clock."""
    on = clip_in_ms + site.start * 1000 // fps
    off = clip_in_ms + (site.start + site.frames) * 1000 // fps
    texts: list[tuple[float, float]] = [
        (box.top, box.top + box.height) for start, end, box in windows if start < off and end > on
    ]
    texts += [(float(top), float(bottom)) for top, bottom in text_rows]
    y = logo_height(texts)
    if y is None:
        return LOGO_CLEAR
    return replace(site, y=y)


def place_panel_labels(
    timeline: Timeline,
    layouter: TextLayouter,
    dissolve_ms: int,
    overlaps: Sequence[int] | None = None,
    *,
    looks: bool = False,
    long_dissolve_ms: int = DEFAULT_LONG_DISSOLVE_MS,
) -> tuple[PanelLabel, ...]:
    """Every panel label of `timeline` and where it goes: the top of its panel, else the bottom
    of its panel (inside the panel and the safe zone), whichever is first clear of every text
    overlay box on screen while the clip is (the boxes the renderer draws, overlays clamped to
    the script); with neither, the label is left out. The renderer and the render validator
    both call this, so the warnings name exactly what the picture leaves out.

    A clip is on screen until the next one has faded in. `overlaps` are the rendered ones
    (`effective_overlaps`: the renderer passes them). Without them (the render validator does
    not probe the source files) the PLANNED overlaps are used: never shorter than the rendered
    ones, so the window can only be wider and a label only judged against more text, not less."""
    clips = timeline.tracks.video
    overlays = _text_windows(timeline, layouter, looks)
    if overlaps is None:
        overlaps = clip_overlaps(clips, dissolve_ms, None, long_dissolve_ms)
    placed: list[PanelLabel] = []
    start = 0
    for index, (clip, overlap) in enumerate(zip(clips, overlaps, strict=True)):
        end = start + clip.duration_ms + overlap  # on screen until the next clip has faded in
        texts = [clip.label, *(panel.label for panel in clip.panels)]
        if any(texts):
            rows = len(texts)
            height = REF_HEIGHT // rows
            blocking = [box for on, off, box in overlays if on < end and start < off]
            for number, text in enumerate(texts):
                if text:
                    placed.append(
                        _place_label(index, number, text, rows, height, blocking, layouter)
                    )
        start += clip.duration_ms
    return tuple(placed)


@dataclass(frozen=True)
class PipPlacement:
    """The corner a `pip` clip's inset goes to; `over_text`: every corner meets on-screen text."""

    clip: int
    corner: str
    over_text: bool

    @property
    def warning(self) -> str:
        return (
            f"the inset of clip {self.clip} (pip) covers on-screen text in every corner and stays "
            f"{self.corner.replace('_', '-')}; move the text or choose another layout"
        )


def _rect_meets_box(rect: Rect, box: TextLayout) -> bool:
    return (
        rect.y < box.top + box.height
        and box.top < rect.y + rect.h
        and rect.x < box.left + box.width
        and box.left < rect.x + rect.w
    )


def place_pips(
    timeline: Timeline,
    layouter: TextLayouter,
    dissolve_ms: int,
    overlaps: Sequence[int] | None = None,
    *,
    looks: bool = False,
    long_dissolve_ms: int = DEFAULT_LONG_DISSOLVE_MS,
) -> tuple[PipPlacement, ...]:
    """The corner of every `pip` clip's inset: top-right, else top-left, bottom-right,
    bottom-left, whichever is first clear of every text overlay box on screen while the clip is
    (same boxes and time window as `place_panel_labels`: a clip is on screen until the next one
    has faded in; `overlaps` are the rendered ones, without them the planned ones are used). With
    none free it stays top-right (`over_text`). Deterministic; the renderer and the render
    validator both call this."""
    clips = timeline.tracks.video
    if not any(clip.layout == "pip" for clip in clips):
        return ()
    overlays = _text_windows(timeline, layouter, looks)
    if overlaps is None:
        overlaps = clip_overlaps(clips, dissolve_ms, None, long_dissolve_ms)
    placed: list[PipPlacement] = []
    start = 0
    for index, (clip, overlap) in enumerate(zip(clips, overlaps, strict=True)):
        end = start + clip.duration_ms + overlap
        if clip.layout == "pip":
            blocking = [box for on, off, box in overlays if on < end and start < off]
            free = next(
                (
                    corner
                    for corner in PIP_CORNERS
                    if not any(_rect_meets_box(pip_rect(corner), box) for box in blocking)
                ),
                None,
            )
            placed.append(PipPlacement(index, free or PIP_CORNERS[0], free is None))
        start += clip.duration_ms
    return tuple(placed)


@dataclass(frozen=True)
class PolaroidPlacement:
    """Where a `polaroid` clip's cards go; `over_text`: no layout keeps every card clear of the
    text on screen, so `cards` is the best one found."""

    clip: int
    cards: tuple[Card, ...]
    over_text: bool

    @property
    def warning(self) -> str:
        return (
            f"the photo cards of clip {self.clip} (polaroid) cover on-screen text (there is text "
            f"above and below and no room left for them); move or shorten the text or choose "
            f"another layout"
        )


def _boxes_hit_by(boxes: Sequence[TextLayout]) -> Callable[[Rect], int]:
    """How many of `boxes` a rectangle meets."""

    def hits(rect: Rect) -> int:
        return sum(_rect_meets_box(rect, box) for box in boxes)

    return hits


def place_polaroids(
    timeline: Timeline,
    layouter: TextLayouter,
    dissolve_ms: int,
    overlaps: Sequence[int] | None = None,
    *,
    looks: bool = False,
    long_dissolve_ms: int = DEFAULT_LONG_DISSOLVE_MS,
) -> tuple[PolaroidPlacement, ...]:
    """The cards of every `polaroid` clip laid out clear of the text overlay boxes on screen
    while the clip is (same boxes and time window as `place_pips`; `overlaps` are the rendered
    ones, without them the planned ones are used). No text on the clip: the usual layout. Else
    `collage.fit_polaroid` moves, shrinks (to 75 %) and tightens the card set until no card meets
    a box; with no such layout the best one is kept (`over_text`). Deterministic; the renderer
    and the render validator both call this."""
    clips = timeline.tracks.video
    if not any(clip.layout == "polaroid" for clip in clips):
        return ()
    overlays = _text_windows(timeline, layouter, looks)
    if overlaps is None:
        overlaps = clip_overlaps(clips, dissolve_ms, None, long_dissolve_ms)
    placed: list[PolaroidPlacement] = []
    start = 0
    for index, (clip, overlap) in enumerate(zip(clips, overlaps, strict=True)):
        end = start + clip.duration_ms + overlap
        if clip.layout == "polaroid":
            blocking = [box for on, off, box in overlays if on < end and start < off]
            cards, over = fit_polaroid(len(clip.panels), _boxes_hit_by(blocking))
            placed.append(PolaroidPlacement(index, cards, over))
        start += clip.duration_ms
    return tuple(placed)


def _place_label(
    index: int,
    number: int,
    text: str,
    rows: int,
    height: int,
    blocking: Sequence[TextLayout],
    layouter: TextLayouter,
) -> PanelLabel:
    cell_top, cell_bottom = number * height, (number + 1) * height
    first = layouter.layout_at(text, "panel_label", panel_label_top(number, rows))
    lowest = min(cell_bottom, REF_HEIGHT - SAFE_ZONE.bottom) - PANEL_LABEL_GAP
    candidates = (first, layouter.layout_at(text, "panel_label", lowest - first.height))
    for layout in candidates:
        inside = cell_top <= layout.top and layout.top + layout.height <= cell_bottom
        if layout.fits and inside and not any(_boxes_meet(layout, box) for box in blocking):
            return PanelLabel(index, number, text, layout)
    if any(layout.fits for layout in candidates):
        return PanelLabel(
            index, number, text, None, "no place in its panel clear of on-screen text"
        )
    problems = dict.fromkeys(problem for layout in candidates for problem in layout.problems)
    return PanelLabel(index, number, text, None, f"it does not fit: {'; '.join(problems)}")


class SiteClip(JoinClip, Protocol):
    """What `plan_threejs_sites` reads of a clip."""

    @property
    def layout(self) -> str: ...
    @property
    def transition_3d(self) -> str | None: ...
    @property
    def overlay_3d(self) -> str | None: ...
    @property
    def steam_open_ms(self) -> int | None: ...


class SiteAssets(Protocol):
    """What `plan_threejs_sites` reads of the assets (`RenderAssets` has all of it)."""

    @property
    def clips(self) -> Mapping[str, ReadAsset]: ...
    @property
    def scene_cues(self) -> Mapping[str, SceneCues]: ...
    @property
    def color_off(self) -> Mapping[str, str]: ...
    @property
    def ocr_scenes(self) -> frozenset[str]: ...
    @property
    def lid_time_scenes(self) -> frozenset[str]: ...
    @property
    def steam_motion(self) -> Mapping[int, float]: ...


class SkippedSite(NamedTuple):
    """A 3D site of clip `clip` the renderer leaves out (`why`: rule and reason)."""

    clip: int
    effect: str
    why: Skip

    @property
    def warning(self) -> str:
        return site_warning(self.effect, self.clip, self.why.reason)


class SitePlan(NamedTuple):
    sites: list[Site]
    skipped: list[SkippedSite]

    @property
    def warnings(self) -> list[str]:
        return [item.warning for item in self.skipped]


def plan_threejs_sites(  # noqa: PLR0912, PLR0914
    clips: Sequence[SiteClip],
    assets: SiteAssets,
    fps: int,
    dissolve_ms: int,
    logo_clear: Callable[[Site], Site | str] | None = None,
    long_dissolve_ms: int = DEFAULT_LONG_DISSOLVE_MS,
    steam_on: bool = True,
) -> SitePlan:
    """THE decision which 3D transitions and overlays of `clips` the renderer draws (K2fix-2e):
    `FilterGraphBuilder.threejs_sites` and the 3D suggestions (planning/suggest_3d.py) both call
    it, so what is proposed is what is drawn. Pure: no settings, no files. The sites that fit, in
    order (transitions, then overlays), and each one left out with its rule (`feasibility`).
    `logo_clear` places a logo among the text on screen (`_logo_clear_of_text`, which needs the
    timeline's text boxes); None: a logo is not placed, so it cannot be left out for text."""
    skipped: list[SkippedSite] = []
    wanted: dict[int, CustomTransition] = {}
    for index, clip in enumerate(clips[:-1]):
        effect = clip.transition_3d
        if effect is None:
            continue
        nxt = clips[index + 1]
        found = transition_skip(
            both_single=clip.layout == "single" and nxt.layout == "single",
            colour=assets.color_off.get(clip.scene_id) or assets.color_off.get(nxt.scene_id),
            swirl_on_text=effect == "swirl"
            and bool({clip.scene_id, nxt.scene_id} & assets.ocr_scenes),
        )
        if found is not None:
            skipped.append(SkippedSite(index, effect, found))
            continue
        wanted[index] = THREEJS_TRANSITIONS[effect]
    while True:  # a transition without room is left out; the others are planned again
        joins = transition_joins(clips, dissolve_ms, assets.clips, fps, wanted, long_dissolve_ms)
        failed = [i for i in wanted if joins[i].custom is not wanted[i]]
        if not failed:
            break
        for i in failed:
            reason = no_room_reason(joins[i].warning, clips[i].transition_out)
            skipped.append(SkippedSite(i, clips[i].transition_3d or "", skip(NO_ROOM, reason)))
            del wanted[i]
    tin = [0]
    for clip in clips:
        tin.append(tin[-1] + clip.duration_ms)
    sites: list[Site] = []
    cuts: dict[int, int] = {}  # clip -> its frame where the 3D transition out of it begins
    for i in wanted:
        join = joins[i]
        cuts[i] = transition_cut(tin[i], tin[i + 1], join.lead, fps)
        total = join.lead + join.frames + join.settle
        sites.append(
            Site(
                "transition",
                clips[i].transition_3d or "",
                i,
                cuts[i],
                total,
                join.lead,
                join.frames,
                join.settle,
            )
        )
    for index, clip in enumerate(clips):
        effect = clip.overlay_3d
        if effect is None:
            continue
        found = overlay_skip(
            single=clip.layout == "single", colour=assets.color_off.get(clip.scene_id)
        )
        into = joins[index - 1] if index - 1 in wanted else None
        lo, hi = overlay_window(
            duration_ms=clip.duration_ms,
            overlap_ms=joins[index].overlap_ms,
            into=None if into is None else (into.frames, into.settle),
            cut=cuts.get(index),
            fps=fps,
        )
        if found is None and effect == "steam3":  # the same rule as the 2D steam (`_place_steam`)
            found, from_ms = steam_skip(
                open_ms=clip.steam_open_ms,
                duration_ms=clip.duration_ms,
                needs_lid_time=clip.scene_id in assets.lid_time_scenes,
                moving=camera_moves(assets.steam_motion, index),
                off=not steam_on,
            )
            if from_ms is not None:  # steam only after the moment the lid comes off
                lo = max(lo, frames_at(from_ms, fps))
        if found is not None:
            skipped.append(SkippedSite(index, effect, found))
            continue
        placed = overlay_site(
            effect,
            index,
            lo,
            hi,
            fps,
            clip.source_in_ms,
            assets.scene_cues.get(clip.scene_id),
        )
        code = OVERLAY_WINDOW
        if not isinstance(placed, str) and placed.effect == "logo3d" and logo_clear is not None:
            placed = logo_clear(placed)
            code = LOGO_TEXT
        if isinstance(placed, str):
            skipped.append(SkippedSite(index, effect, skip(code, placed)))
        else:
            sites.append(placed)
    return SitePlan(sites, skipped)


class FilterGraphBuilder:
    def __init__(self, settings: Settings, layouter: TextLayouter | None = None) -> None:
        self.settings = settings
        self._layouter = layouter

    def layouter_for(self, font: Path | None) -> TextLayouter:
        if self._layouter is not None:
            return self._layouter
        return TextLayouter(
            PillowMeasure(font) if font is not None else ApproxMeasure(),
            balance=self.settings.render_text_looks,
        )

    def build(
        self,
        draft: TimelineDraft,
        assets: RenderAssets,
        *,
        quality: RenderQuality = RenderQuality.REVIEW,
        ffmpeg: str = "ffmpeg",
        output: Path | None = None,
    ) -> FfmpegPlan:
        timeline = draft.timeline
        clips = list(timeline.tracks.video)
        profile = profile_for(quality, self.settings)
        fps = self.settings.render_fps
        for clip in clips:
            for scene_id in (clip.scene_id, *(panel.scene_id for panel in clip.panels)):
                if scene_id not in assets.clips:
                    raise FilterGraphError(f"no source file was resolved for scene {scene_id!r}")
        warnings: list[str] = []
        glow = self._bloom_strengths(clips, assets, warnings)
        if self.settings.render_region_focus:  # the dish the scene shows is where a zoom aims
            self._focus_on_dish(clips, assets)
        card = assets.end_card if timeline.end_card else None
        card_layout = self._card_layout(card, assets, warnings) if card is not None else None

        durations = [clip.duration_ms for clip in clips]
        if self.settings.render_text_looks:
            draft = self._place_by_dish(draft, assets)  # a look keeps off the dish ...
            timeline = draft.timeline
        if self.settings.render_text_looks and assets.source_text:  # ... and off the clip's text
            draft = self._clear_of_source_text(draft, assets, durations, warnings)
            timeline = draft.timeline
        if self.settings.render_text_looks and assets.region_avoid:  # ... and off dishes, faces
            draft = self._clear_of_regions(draft, assets, durations, warnings)
            timeline = draft.timeline
        if self.settings.render_text_looks:  # ... and two texts shown together keep apart
            draft = self._separate_texts(draft, assets, durations, warnings)
            timeline = draft.timeline
        layers = assets.threejs if self.settings.render_threejs else ()
        joins, drawn_3d, overlays_3d = self._threejs_joins(clips, assets, fps, warnings, layers)
        if drawn_3d:  # the next clip's text waits for its picture (J2-fix a)
            draft = self._texts_after_3d(draft, clips, drawn_3d, fps, warnings)
            timeline = draft.timeline
        overlaps = [join.overlap_ms for join in joins]
        # Each clip is longer by its overlap with the next one: the joined video keeps the plan.
        lengths = [d + o for d, o in zip(durations, overlaps, strict=True)]
        windows = [
            _read_window(clip.source_in_ms, clip.duration_ms, overlap, assets.clips[clip.scene_id])
            for clip, overlap in zip(clips, overlaps, strict=True)
        ]
        body = sum(durations)
        expected = rendered_duration_ms(body, card_layout is not None)
        total = _seconds(expected)
        labels = self._place_labels(draft, assets, overlaps, warnings)
        pips = {p.clip: p for p in self._place_pips(draft, assets, overlaps, warnings)}
        polaroids = {p.clip: p for p in self._place_polaroids(draft, assets, overlaps, warnings)}
        checklist = self._place_checklist(draft, assets, body, warnings, labels)
        listed: list[tuple[int, int, Rect]] = (
            []
            if checklist is None
            else [(checklist.on_ms, checklist.off_ms, checklist.rect)]  # tags keep clear of it
        )
        glass_tags = self._place_glass_tags(draft, assets, body, warnings, listed)
        stickers = self._place_stickers(
            draft,
            assets,
            body,
            warnings,
            [
                *listed,
                *((tag.on_ms, tag.on_ms + tag.life_ms, _glass_reach(tag)) for tag in glass_tags),
            ],  # the stickers keep clear of the checklist and of the tags
        )
        steams = (
            self._place_steam(
                clips,
                warnings,
                assets.lid_time_scenes,
                assets.steam_focus if self.settings.render_region_focus else None,
                assets.steam_motion,
            )
            if self.settings.render_steam
            else self._steam_off(clips, warnings)
        )
        annotations: list[AnnotationPlan] = []
        if self.settings.render_text_looks and assets.font is not None:  # hand-drawn rings, arrows
            annotations, left_out = place_annotations(
                timeline,
                self.layouter_for(assets.font),
                timeline.font_pack or DEFAULT_FONT_PACK,
                body,
                assets.dish_focus,
            )
            for problem in left_out:
                message = (
                    f"{problem.code}: clip {problem.clip} annotation {problem.index} is left out: "
                    f"{problem.message}"
                )
                logger.warning(message)
                warnings.append(message)

        args: list[str] = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
        for clip, window in zip(clips, windows, strict=True):
            args += [
                *SAFE_INPUT_ARGS,
                "-ss", _seconds(window.seek_ms), "-t", _seconds(window.read_ms),
                "-i", str(assets.clips[clip.scene_id].source),
            ]  # fmt: skip
        next_input = len(clips)
        panel_inputs: dict[tuple[int, int], int] = {}  # (clip, panel) -> input number
        panel_windows: dict[tuple[int, int], _Window] = {}
        for index, (clip, length) in enumerate(zip(clips, lengths, strict=True)):
            for number, panel in enumerate(clip.panels):
                panel_inputs[(index, number)] = next_input
                next_input += 1
                asset = assets.clips[panel.scene_id]
                # a panel lasts as long as its clip's planned length; with a soft transition it
                # holds its last frame for the (rendered) overlap, never read past its source_out
                window = _read_window(panel.source_in_ms, panel.duration_ms, 0, asset)
                panel_windows[(index, number)] = replace(
                    window, tail_ms=window.tail_ms + length - panel.duration_ms
                )
                args += [
                    *SAFE_INPUT_ARGS,
                    "-ss", _seconds(window.seek_ms), "-t", _seconds(window.read_ms),
                    "-i", str(asset.source),
                ]  # fmt: skip
        voice_index = music_index = map_index = -1
        if assets.voiceover is not None:
            voice_index, next_input = next_input, next_input + 1
            args += [*SAFE_INPUT_ARGS, "-i", str(assets.voiceover.path)]
        if assets.music is not None:
            music_index, next_input = next_input, next_input + 1
            args += [*SAFE_INPUT_ARGS, "-stream_loop", "-1", "-i", str(assets.music.path)]
        map_path = card.map_path if card is not None else None
        if map_path is not None and card_layout is not None and card_layout.image is not None:
            map_index, next_input = next_input, next_input + 1
            args += [*IMAGE_INPUT_ARGS, "-i", str(map_path)]
        sticker_inputs: dict[int, int] = {}  # clip -> input number of its picture
        for sticker in stickers:
            sticker_inputs[sticker.clip] = next_input
            next_input += 1
            args += [*IMAGE_INPUT_ARGS, "-i", str(sticker.path)]
        check_inputs: list[int] = []  # input numbers of the checklist's pictures (0..n ticked)
        check_pictures: list[StagedFile] = []
        if checklist is not None:
            pix = checklist_pixels(checklist, profile.scale)
            for ticked in range(len(checklist.rows) + 1):
                name = f"check_{ticked}.png"
                picture = checklist_png(
                    len(checklist.rows),
                    ticked,
                    pix.width,
                    pix.height,
                    pix.row,
                    pix.gap,
                    pix.pad,
                    pix.icon,
                )
                check_pictures.append(StagedFile(name, data=picture))
                check_inputs.append(next_input)
                next_input += 1
                args += [*IMAGE_INPUT_ARGS, "-i", name]
        layer_inputs: dict[tuple[str, int], int] = {}  # (kind, clip) -> input of a 3D layer
        for layer in (*drawn_3d.values(), *overlays_3d.values()):
            layer_inputs[(layer.site.kind, layer.site.clip)] = next_input
            next_input += 1
            args += [*SAFE_INPUT_ARGS, "-i", str(layer.path)]

        chains: list[str] = []
        full = (profile.width, profile.height)
        label_files: list[StagedFile] = []
        pulled = self._pulled(timeline)
        retimed: set[int] = set()  # clips whose frames speed_ramp / boomerang re-time
        for index, (clip, length, window) in enumerate(zip(clips, lengths, windows, strict=True)):
            if clip.layout == "single":
                moving, motion_note = self._moving(index, clip, fps)
                if motion_note is not None:
                    logger.warning(motion_note)
                    warnings.append(motion_note)
                if moving.motion in RETIMING_MOTIONS:
                    retimed.add(index)  # its own sound would no longer match the picture
                overlay_3d = overlays_3d.get(index)
                chains.append(
                    self._clip_video(
                        index,
                        f"v{index}" if overlay_3d is None else f"td{index}_v",
                        length,
                        window,
                        full,
                        fps,
                        self._single_tail(index, clip, moving, length, fps, full, pulled, glow),
                        self.settings.render_finish_grade,
                    )
                )
                if overlay_3d is not None:  # on the clip's own stream: a join carries it
                    chains += overlay_chains(
                        overlay_3d.site,
                        APPROVED_EFFECTS[overlay_3d.site.effect].mode,
                        layer_inputs[("overlay", index)],
                        f"td{index}_v",
                        f"v{index}",
                        fps,
                        full,
                    )
                continue
            if clip.layout == "pip":
                chains += self._pip(
                    index,
                    clip,
                    length,
                    window,
                    panel_inputs,
                    panel_windows,
                    pips[index],
                    profile,
                    fps,
                    glow.get(index, BLOOM_STRENGTH),
                )
                continue
            if clip.layout == "polaroid":
                chains += self._polaroid(
                    index,
                    clip,
                    length,
                    window,
                    panel_inputs,
                    panel_windows,
                    polaroids[index].cards,
                    profile,
                    fps,
                    glow.get(index, BLOOM_STRENGTH),
                )
                continue
            mine = [label for label in labels if label.clip == index]
            stacked, files = self._panel_stack(
                index,
                clip,
                length,
                window,
                panel_inputs,
                panel_windows,
                mine,
                profile,
                fps,
                glow.get(index, BLOOM_STRENGTH),
            )
            chains += stacked
            label_files += files
        audio = timeline.tracks.audio
        keep = keeps_source_audio(audio, self.settings)  # False: no source audio enters the graph
        if keep:
            for index, (clip, length, window) in enumerate(
                zip(clips, lengths, windows, strict=True)
            ):
                chains.append(
                    self._clip_audio(
                        index,
                        length,
                        assets.clips[clip.scene_id],
                        window.head_ms,
                        silent=index in retimed,
                    )
                )
        chains += self._join(
            clips,
            lengths,
            overlaps,
            fps,
            with_audio=keep,
            joins=joins,
            size=full,
            drawn={
                i: (layer.site, layer_inputs[("transition", i)]) for i, layer in drawn_3d.items()
            },
        )

        layouts, staged, text_parts = self._text(draft, assets, profile, body, warnings)
        look_inputs: dict[int, int] = {}  # overlay -> input number of its look picture
        piece_inputs: dict[int, tuple[int, ...]] = {}  # overlay -> the inputs of its pieces
        for part in text_parts:
            if isinstance(part, _LookLayer) and part.end_ms > part.start_ms:
                look_inputs[part.index] = next_input
                if part.pieces:
                    piece_inputs[part.index] = tuple(
                        range(next_input, next_input + len(part.pieces))
                    )
                    for piece in part.pieces:
                        args += [*IMAGE_INPUT_ARGS, "-i", piece.file_name]
                    next_input += len(part.pieces)
                    continue
                next_input += 1
                args += [*IMAGE_INPUT_ARGS, "-i", part.look.file_name]
        annotation_inputs: list[int] = []  # input numbers of the annotation pictures
        for plan in annotations:
            annotation_inputs.append(next_input)
            next_input += 1
            args += [*IMAGE_INPUT_ARGS, "-i", plan.file_name]
        numeral_chains, head, numeral_files = self._numerals(clips, assets, profile, fps, body)
        chains += numeral_chains  # before the text chain: the text stays on top of the digit
        sticker_chains, head = self._sticker_chains(stickers, sticker_inputs, profile, fps, head)
        chains += sticker_chains  # above the picture and the numeral, below the text
        for steam in steams:
            out = f"vm{steam.clip}"
            chains += steam_chains(steam, profile.scale, fps, head, out)
            head = out  # the vapour is above the sticker, below the text
        glass_files: list[StagedFile] = []
        for tag in glass_tags:
            out = f"vg{tag.clip}"
            chains += glass_chains(tag, profile.scale, fps, body, FONT_NAME, head, out)
            glass_files.append(StagedFile(f"glass_{tag.clip:02d}.txt", text=tag.text))
            head = out  # the tag is above the vapour, below the text
        check_files: list[StagedFile] = []
        if checklist is not None:
            chains += checklist_chains(
                checklist, profile.scale, fps, FONT_NAME, check_inputs, head, "vcl"
            )
            head = "vcl"  # the checklist is above the tags, below the text
            check_files = [
                StagedFile(f"check_{line:02d}.txt", text=row.name)
                for line, row in enumerate(checklist.rows)
            ]
        for number, (plan, source) in enumerate(zip(annotations, annotation_inputs, strict=True)):
            drawn, head = annotation_chains(plan, source, profile.scale, fps, head, number)
            chains += drawn  # the rings and arrows are above the checklist, below the text
        if any(isinstance(part, (_LookLayer, _TurnedText)) for part in text_parts):
            look_chains, head, text_chain = self._look_chains(
                text_parts, look_inputs, profile, fps, head, piece_inputs
            )
            chains += look_chains  # the text, in overlay order, above the checklist
        else:
            text_chain = ",".join(str(part) for part in text_parts) + "," if text_parts else ""
        card_files: list[StagedFile] = []
        if card_layout is None:
            chains.append(f"[{head}]{text_chain}format=yuv420p[vout]")
        else:
            chains.append(f"[{head}]{text_chain}format=yuv420p[vmain]")
            card_chains, card_files = self._end_card(card_layout, profile, fps, map_index)
            chains += card_chains
            chains.append("[vmain][vcard]concat=n=2:v=1:a=0[vout]")
        staged = (
            *self._with_font(
                staged,
                assets,
                bool(label_files or card_files or numeral_files or glass_files or check_files),
            ),
            *label_files,
            *card_files,
            *numeral_files,
            *glass_files,
            *check_pictures,
            *check_files,
            *(StagedFile(plan.file_name, data=plan.picture.png) for plan in annotations),
        )

        # Ducking needs something to duck: the source bed and/or the music.
        ducking = bool(
            audio.ducking and assets.voiceover is not None and (keep or assets.music is not None)
        )
        chains += self._audio_mix(
            assets,
            expected,
            total,
            voice_index,
            music_index,
            ducking,
            keep_source=keep,
            voice_start_ms=audio.voiceover.start_ms or 0,
            pad_bed=card_layout is not None,
        )
        graph = ";".join(chains)
        if len(graph) > FILTER_GRAPH_FILE_MIN_CHARS:  # too long for a command line
            staged = (*staged, StagedFile(FILTER_GRAPH_FILE, text=graph))
            args += ["-/filter_complex", FILTER_GRAPH_FILE]
        else:
            args += ["-filter_complex", graph]

        target = output or Path("out.mp4")
        args += [
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", profile.preset, "-crf", str(profile.crf),
            "-profile:v", "high", "-pix_fmt", "yuv420p", "-r", str(fps), "-fps_mode", "cfr",
            "-g", str(fps * 2), "-c:a", "aac", "-b:a", profile.audio_bitrate,
            "-ar", str(AUDIO_RATE), "-ac", "2", "-t", total,
            "-map_metadata", "-1", "-movflags", "+faststart", "-f", "mp4", str(target),
        ]  # fmt: skip
        return FfmpegPlan(
            argv=tuple(args),
            output=target,
            staged=staged,
            filter_graph=graph,
            expected_duration_ms=expected,
            time_points=self._time_points(durations),  # the script only, never the card
            layouts=layouts,
            warnings=tuple(warnings),
            has_voiceover=assets.voiceover is not None,
            has_music=assets.music is not None,
            ducking=ducking,
            end_card_ms=END_CARD_MS if card_layout is not None else 0,
        )

    # ------------------------------------------------------------------ clips
    @staticmethod
    def _bloom_strengths(
        clips: list[VideoClip], assets: RenderAssets, warnings: list[str]
    ) -> dict[int, float]:
        """warm_bloom's opacity per clip: weaker on a brighter scene; a clip too bright for it is
        drawn without a look (`clips` is changed in place, warned about)."""
        glow: dict[int, float] = {}
        for index, clip in enumerate(clips):
            if clip.look != "warm_bloom":
                continue
            glow[index] = bloom_strength(assets.clips[clip.scene_id])
            if not glow[index]:
                message = (
                    f"warm_bloom_skipped_bright: clip {index} is too bright for warm_bloom; "
                    "drawn without a look"
                )
                logger.warning(message)
                warnings.append(message)
                clips[index] = clip.model_copy(update={"look": "none"})
                del glow[index]
        return glow

    @staticmethod
    def _moving(index: int, clip: VideoClip, fps: int) -> tuple[VideoClip, str | None]:
        """A one-panel clip with the motion it is drawn with (a motion without room: push_in or
        none) and the warning about that, if any."""
        if clip.motion == "freeze_push" and freeze_plan(clip.duration_ms, fps) is None:
            message = f"motion_simplified: clip {index} is too short to freeze; drawn as push_in"
            return clip.model_copy(update={"motion": "push_in"}), message
        if clip.motion in TIME_MOTIONS + tuple(INTRO_MIN_MS) and (
            (clip.motion in INTRO_MIN_MS and clip.duration_ms < INTRO_MIN_MS[clip.motion])
            or (clip.motion in TIME_MOTIONS and _time_plan(clip, fps) is None)
        ):
            message = (
                f"motion_simplified: clip {index} is too short for {clip.motion}; "
                "drawn without motion"
            )
            return clip.model_copy(update={"motion": "none"}), message
        return clip, None

    def _single_tail(  # noqa: PLR0913
        self,
        index: int,
        clip: VideoClip,
        moving: VideoClip,
        length: int,
        fps: int,
        full: tuple[int, int],
        pulled: bool,
        glow: Mapping[int, float],
    ) -> str:
        """The motion and look filters of a one-panel clip (after its crop)."""
        if index == 0 and pulled and moving.motion == "none":
            motion = self._pull(fps)  # the hook punches: the picture is pulled back
        else:
            motion = self._motion(moving, length, fps, full, index)
        return motion + _look(clip, length, full, index, glow.get(index, BLOOM_STRENGTH))

    def _pulled(self, timeline: Timeline) -> bool:
        """The hook punches, so the first clip's picture is pulled back (a hook drawn as a look
        moves as a picture: no pull)."""
        looks = self.settings.render_text_looks
        return any(
            _is_hook_punch(overlay) and _drawn_look(overlay, timeline, looks) is None
            for overlay in timeline.tracks.text
        )

    # ------------------------------------------------------------------ 3D (Three.js) layers
    def threejs_sites(
        self, draft: TimelineDraft, assets: RenderAssets, fps: int
    ) -> tuple[list[Site], list[str]]:
        """The 3D transitions and overlays of the timeline that can be drawn (rendering/threejs/
        graph.py) and a `threejs_skipped` warning for each one that cannot. Empty with
        `render_threejs` off. The decision is `plan_threejs_sites`, shared with the 3D
        suggestions; only the placing of a logo among the text on screen is done here."""
        if not self.settings.render_threejs:
            return [], []
        clips = list(draft.timeline.tracks.video)
        tin = [0]
        for clip in clips:
            tin.append(tin[-1] + clip.duration_ms)
        plan = plan_threejs_sites(
            clips,
            assets,
            fps,
            self.settings.render_dissolve_ms,
            lambda site: self._logo_clear_of_text(draft, assets, site, tin[site.clip], fps),
            self.settings.render_long_dissolve_ms,
            self.settings.render_steam,
        )
        for message in plan.warnings:
            logger.warning(message)
        return plan.sites, plan.warnings

    def _logo_clear_of_text(
        self, draft: TimelineDraft, assets: RenderAssets, site: Site, clip_in_ms: int, fps: int
    ) -> Site | str:
        """The logo site at the first height no text on screen with it meets (the text boxes the
        render draws, `_text_windows`), or why there is none."""
        looks = self.settings.render_text_looks
        windows = _text_windows(draft.timeline, self.layouter_for(assets.font), looks)
        cues = assets.scene_cues.get(draft.timeline.tracks.video[site.clip].scene_id)
        return place_logo(site, clip_in_ms, windows, () if cues is None else cues.text_rows, fps)

    def threejs_taps(
        self,
        draft: TimelineDraft,
        assets: RenderAssets,
        *,
        quality: RenderQuality = RenderQuality.REVIEW,
        ffmpeg: str = "ffmpeg",
    ) -> tuple[list[TapPlan], list[str]]:
        """For every 3D site that can be drawn (`threejs_sites`), the FFmpeg command that cuts
        what its page needs from the clips' OWN chains (the same read window, crop, motion and
        look as `build`), so a rendered segment continues the picture. Pure, like `build`."""
        fps = self.settings.render_fps
        sites, warnings = self.threejs_sites(draft, assets, fps)
        if not sites:
            return [], warnings
        clips = list(draft.timeline.tracks.video)
        glow = self._bloom_strengths(clips, assets, [])  # warned about by the render itself
        wanted = {s.clip: THREEJS_TRANSITIONS[s.effect] for s in sites if s.kind == "transition"}
        joins = transition_joins(
            clips,
            self.settings.render_dissolve_ms,
            assets.clips,
            fps,
            wanted,
            self.settings.render_long_dissolve_ms,
        )
        lengths = [c.duration_ms + j.overlap_ms for c, j in zip(clips, joins, strict=True)]
        windows = [
            _read_window(c.source_in_ms, c.duration_ms, j.overlap_ms, assets.clips[c.scene_id])
            for c, j in zip(clips, joins, strict=True)
        ]
        profile = profile_for(quality, self.settings)
        full = (profile.width, profile.height)
        pulled = self._pulled(draft.timeline)

        def stream(index: int, number: int) -> tuple[list[str], str]:
            """The input args and the chain of clip `index` as input `number` ([s<number>])."""
            clip, window = clips[index], windows[index]
            moving, _ = self._moving(index, clip, fps)
            tail = self._single_tail(index, clip, moving, lengths[index], fps, full, pulled, glow)
            args = [
                *SAFE_INPUT_ARGS,
                "-ss", _seconds(window.seek_ms), "-t", _seconds(window.read_ms),
                "-i", str(assets.clips[clip.scene_id].source),
            ]  # fmt: skip
            chain = self._clip_video(
                number,
                f"s{number}",
                lengths[index],
                window,
                full,
                fps,
                tail,
                self.settings.render_finish_grade,
            )
            return args, chain

        taps: list[TapPlan] = []
        for site in sites:
            cuts: list[tuple[int, int, int, str]] = []  # (clip, first, end, output)
            if site.kind == "transition":
                cuts = [
                    (site.clip, site.start, site.start + site.lead + site.overlap, "a"),
                    (site.clip + 1, 0, site.overlap + site.settle, "b"),
                ]
            elif site.effect == "logo3d":
                cuts = [(site.clip, site.start, site.start + site.frames, "a")]
            elif site.effect == "carousel":
                cuts = self._carousel_cards(site, clips, fps, assets.color_off)
            else:
                cuts = [(site.clip, site.start, site.start + site.frames, TAP_VIDEO)]
            args = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
            chains: list[str] = []
            outputs: list[str] = []
            for number, (index, first, end, name) in enumerate(cuts):
                inputs, chain = stream(index, number)
                args += inputs
                # one frame per 1/fps slot, as the render's overlays and joins see the stream (a
                # source with gaps would otherwise shift by a frame); a stream a frame or two
                # short of its nominal length holds its last frame
                pad = f"fps={fps},tpad=stop={end - first}:stop_mode=clone"
                cut = f"{pad},trim=start_frame={first}:end_frame={end},setpts=PTS-STARTPTS"
                if name == TAP_VIDEO:
                    chains.append(f"{chain};[s{number}]{cut}[o{number}]")
                    outputs += [
                        "-map", f"[o{number}]", "-c:v", "libx264", "-preset", "veryfast",
                        "-crf", "12", "-pix_fmt", "yuv420p", "-an", name,
                    ]  # fmt: skip
                    continue
                chains.append(f"{chain};[s{number}]{cut},{jpeg_frames()}[o{number}]")
                if name.endswith(".jpg"):  # one carousel card
                    outputs += ["-map", f"[o{number}]", "-frames:v", "1", "-q:v", "2"]
                    outputs += ["-update", "1", name]
                else:
                    outputs += ["-map", f"[o{number}]", "-q:v", "2", "-start_number", "1"]
                    outputs += [f"{name}/f%04d.jpg"]
            args += ["-filter_complex", ";".join(chains), *outputs]
            taps.append(TapPlan(site, tuple(args), tap_dirs(site)))
        return taps, warnings

    @staticmethod
    def _texts_after_3d(
        draft: TimelineDraft,
        clips: Sequence[VideoClip],
        drawn: Mapping[int, ThreeJsLayer],
        fps: int,
        warnings: list[str],
    ) -> TimelineDraft:
        """A text that would come up during a drawn 3D transition, before its new picture covers
        half the frame (`swap_frame`), comes up there instead; its end stays. When what is left
        is shorter than it takes to read (TEXT_MS_PER_WORD a word, TEXT_MIN_READ_MS at least) it
        keeps its start and a `threejs_text_kept` warning says so."""
        tin = [0]
        for clip in clips:
            tin.append(tin[-1] + clip.duration_ms)
        windows: list[tuple[int, int]] = []  # (first ms of the segment, ms of its swap)
        for index, layer in sorted(drawn.items()):
            first = frames_at(tin[index + 1], fps) - layer.site.lead
            swap = first + swap_frame(layer.site, fps)
            windows.append((first * 1000 // fps, -(-swap * 1000 // fps)))
        texts = list(draft.timeline.tracks.text)
        changed = False
        for number, text in enumerate(texts):
            for on, swap in windows:
                if not on <= text.start_ms < swap:
                    continue
                need = max(TEXT_MIN_READ_MS, TEXT_MS_PER_WORD * len(text.text.split()))
                left = text.end_ms - swap
                if left >= need:
                    texts[number] = text.model_copy(update={"start_ms": swap})
                    changed = True
                else:
                    message = (
                        f"threejs_text_kept: text {number} keeps its start {text.start_ms} ms "
                        f"(from the 3D swap at {swap} ms it would have {left} ms, it needs {need})"
                    )
                    logger.warning(message)
                    warnings.append(message)
                break
        if not changed:
            return draft
        timeline = draft.timeline
        tracks = timeline.tracks.model_copy(update={"text": texts})
        return draft.model_copy(update={"timeline": timeline.model_copy(update={"tracks": tracks})})

    @staticmethod
    def _carousel_cards(
        site: Site, clips: Sequence[VideoClip], fps: int, off: Mapping[str, str]
    ) -> list[tuple[int, int, int, str]]:
        """The four cards of a carousel (`cards/card1-4.jpg`): the middle frame of up to three
        other one-picture clips of the video (other scenes first, in timeline order; never a
        scene in `off`, whose source is not BT.709), filled up
        with frames of its own clip; the last card is its clip's frame right after the carousel,
        where it lands, so the clip goes on from there."""
        own = clips[site.clip]
        others: list[int] = []
        seen = {own.scene_id}
        for index, clip in enumerate(clips):
            if (
                index != site.clip
                and clip.layout == "single"
                and clip.scene_id not in seen
                and clip.scene_id not in off
            ):
                others.append(index)
                seen.add(clip.scene_id)
        picks = [(i, frames_at(clips[i].duration_ms // 2, fps)) for i in others[:3]]
        step = max(1, site.frames // 3)
        while len(picks) < 3:  # noqa: PLR2004
            picks.append((site.clip, site.start + step * len(picks)))
        landing = site.start + site.frames
        picks.append((site.clip, landing))
        return [(i, k, k + 1, f"cards/card{n + 1}.jpg") for n, (i, k) in enumerate(picks)]

    def _threejs_joins(
        self,
        clips: list[VideoClip],
        assets: RenderAssets,
        fps: int,
        warnings: list[str],
        layers: Sequence[ThreeJsLayer],
    ) -> tuple[list[TransitionJoin], dict[int, ThreeJsLayer], dict[int, ThreeJsLayer]]:
        """How each clip is rendered into the NEXT one (its overlap: 0 for a cut, or for too
        little footage left; the last clip has none), with the rendered 3D transitions in place,
        and the 3D layers that are drawn (transitions by clip A, overlays by clip). A custom
        transition drawn as its fallback is warned about; so is a layer that no longer fits its
        window (it was planned for other clips): it is left out. No layers: the joins as ever."""
        drawn = {
            layer.site.clip: layer
            for layer in layers
            if layer.site.kind == "transition" and layer.site.clip < len(clips) - 1
        }
        while True:
            overrides = {i: THREEJS_TRANSITIONS[layer.site.effect] for i, layer in drawn.items()}
            joins = transition_joins(
                clips,
                self.settings.render_dissolve_ms,
                assets.clips,
                fps,
                overrides or None,
                self.settings.render_long_dissolve_ms,
            )
            stale = [
                i
                for i, layer in drawn.items()
                if joins[i].custom is not overrides[i]
                or (joins[i].lead, joins[i].frames, joins[i].settle)
                != (layer.site.lead, layer.site.overlap, layer.site.settle)
            ]
            if not stale:
                break
            for i in stale:
                warnings.append(site_warning(drawn[i].site.effect, i, "its window changed"))
                del drawn[i]
        for join in joins:  # what _joins warns about, once
            if join.warning is not None:
                logger.warning(join.warning)
                warnings.append(join.warning)
        overlays: dict[int, ThreeJsLayer] = {}
        for layer in layers:
            site = layer.site
            if site.kind != "overlay" or site.clip >= len(clips):
                continue
            total = _frames(clips[site.clip].duration_ms + joins[site.clip].overlap_ms, fps)
            if clips[site.clip].layout != "single" or site.start + site.frames > total:
                warnings.append(site_warning(site.effect, site.clip, "its window changed"))
                continue
            overlays[site.clip] = layer
        return joins, drawn, overlays

    # ------------------------------------------------------------------ video
    def _place_labels(
        self,
        draft: TimelineDraft,
        assets: RenderAssets,
        overlaps: Sequence[int],
        warnings: list[str],
    ) -> tuple[PanelLabel, ...]:
        clips = draft.timeline.tracks.video
        if not any(clip.label or any(p.label for p in clip.panels) for clip in clips):
            return ()
        if assets.font is None:
            raise FilterGraphError("no font with Vietnamese support was found for panel labels")
        labels = place_panel_labels(
            draft.timeline,
            self.layouter_for(assets.font),
            self.settings.render_dissolve_ms,
            overlaps,
            looks=self.settings.render_text_looks,
            long_dissolve_ms=self.settings.render_long_dissolve_ms,
        )
        for label in labels:
            if label.layout is None:
                message = f"panel_label_dropped: {label.warning}"
                logger.warning(message)
                warnings.append(message)
        return labels

    def _place_pips(
        self,
        draft: TimelineDraft,
        assets: RenderAssets,
        overlaps: Sequence[int],
        warnings: list[str],
    ) -> tuple[PipPlacement, ...]:
        if not any(clip.layout == "pip" for clip in draft.timeline.tracks.video):
            return ()
        placed = place_pips(
            draft.timeline,
            self.layouter_for(assets.font),
            self.settings.render_dissolve_ms,
            overlaps,
            looks=self.settings.render_text_looks,
            long_dissolve_ms=self.settings.render_long_dissolve_ms,
        )
        for pip in placed:
            if pip.over_text:
                message = f"pip_over_text: {pip.warning}"
                logger.warning(message)
                warnings.append(message)
        return placed

    def _place_polaroids(
        self,
        draft: TimelineDraft,
        assets: RenderAssets,
        overlaps: Sequence[int],
        warnings: list[str],
    ) -> tuple[PolaroidPlacement, ...]:
        if not any(clip.layout == "polaroid" for clip in draft.timeline.tracks.video):
            return ()
        placed = place_polaroids(
            draft.timeline,
            self.layouter_for(assets.font),
            self.settings.render_dissolve_ms,
            overlaps,
            looks=self.settings.render_text_looks,
            long_dissolve_ms=self.settings.render_long_dissolve_ms,
        )
        for polaroid in placed:
            if polaroid.over_text:
                message = f"polaroid_over_text: {polaroid.warning}"
                logger.warning(message)
                warnings.append(message)
        return placed

    @staticmethod
    def _clip_video(
        source: int,
        label: str,
        length_ms: int,
        window: _Window,
        size: tuple[int, int],
        fps: int,
        tail: str = "",
        grade: bool = False,
        border: str = "",
    ) -> str:
        """Input `source` cut to `length_ms`, covering `size` (centre crop), into `[label]`.
        The first `window.head_ms` of the length is its first frame held (the source's first
        frames sit in the scene's edge guard) and the last `window.tail_ms` its last frame held
        (the source had no more: the edge guard, unknown bounds, or a panel); `tail` is appended
        after the trim (motion, look). `grade` (the finish grade, `render_finish_grade`) scales
        with lanczos and ends the picture with `finish_grade`; `border` (a photo border) comes
        after it, so the white of a frame is never graded."""
        w, h = size
        pad = _seconds(1000 + window.tail_ms) if window.tail_ms else "1"  # 1 s safety either way
        head = (
            f"start_mode=clone:start_duration={_seconds(window.head_ms)}:" if window.head_ms else ""
        )
        scaling = ":flags=lanczos" if grade else ""
        return (
            f"[{source}:v:0]fps={fps},tpad={head}stop_mode=clone:stop_duration={pad},"
            f"scale={w}:{h}:force_original_aspect_ratio=increase{scaling},crop={w}:{h},setsar=1,"
            f"format=yuv420p,trim=duration={_seconds(length_ms)},setpts=PTS-STARTPTS{tail}"
            f"{finish_grade() if grade else ''}{border}[{label}]"
        )

    @staticmethod
    def _pull(fps: int) -> str:
        """The first clip's picture while the hook punches: a centred window 1/PULL_FROM of the
        frame that opens to the whole frame in PULL_MS (expo-out, exactly the frame from then
        on; the same `perspective` window as the zooms)."""
        frames = max(1, round(PULL_MS * fps / 1000))
        # FFmpeg's `perspective` counts `on` from 1 (measured: x0='on*100' is 100 on the first
        # frame), so the frame index is `on-1`; `max` keeps a build that counts from 0 right.
        n = "max(on-1,0)"
        zoom = f"1+{PULL_FROM - 1:g}*exp(-6.931*min({n}/{frames},1))*lt({n},{frames})"
        half_w, half_h = f"W/2/({zoom})", f"H/2/({zoom})"
        return _window(f"W/2-{half_w}", f"W/2+{half_w}", f"H/2-{half_h}", f"H/2+{half_h}")

    @staticmethod
    def _motion(
        clip: VideoClip, length_ms: int, fps: int, size: tuple[int, int], index: int = 0
    ) -> str:
        """Filters (with a leading comma) that move the cropped clip; '' for `none`. `size` is
        the (width, height) the clip was cropped to; `index` (the clip's number) names the pads
        of the motions that are more than one filter (speed_ramp, boomerang)."""
        if clip.motion == "none":
            return ""
        if clip.motion == "speed_ramp":
            slow = ramp_plan(clip.duration_ms, fps)
            return "" if slow is None else _ramp(slow, fps, index)
        if clip.motion == "boomerang":
            swing = boomerang_plan(clip.duration_ms, fps)
            return "" if swing is None else _boomerang(swing, length_ms, fps, index)
        if clip.motion in INTRO_MIN_MS and clip.duration_ms < INTRO_MIN_MS[clip.motion]:
            return ""  # no room for the effect (the caller warned)
        if clip.motion == "letterbox":
            return _letterbox(size, fps, index)
        if clip.motion == "spotlight":
            x, y = (clip.focus.x, clip.focus.y) if clip.focus is not None else (0.5, 0.5)
            return f",vignette=angle={SPOTLIGHT_ANGLE}:x0=w*{x:.3f}:y0=h*{y:.3f}"
        last = max(1, round(length_ms * fps / 1000) - 1)  # frame index of the clip's end
        if clip.motion == "swing":
            w, h = size
            period = length_ms / 1000
            radians = SWING_DEGREES * math.pi / 180
            return (
                f",scale=trunc(iw*{SWING_SCALE:g}/2)*2:trunc(ih*{SWING_SCALE:g}/2)*2,"
                f"rotate=a='{radians:.6f}*sin(2*PI*t/{period:.3f})':ow=iw:oh=ih:c=black,"
                f"crop={w}:{h},setsar=1"
            )
        if clip.motion in ("pan_left", "pan_right", "pan_up", "pan_down"):
            # a window 1/PAN_ZOOM of the frame; its centre travels from one edge to the other
            half_w, half_h = f"W/2/{PAN_ZOOM:g}", f"H/2/{PAN_ZOOM:g}"
            p = f"on/{last}"  # 0 at the first frame, 1 at the last
            if clip.motion == "pan_right":
                cx, cy = f"({half_w}+(W-2*{half_w})*{p})", "H/2"
            elif clip.motion == "pan_left":
                cx, cy = f"(W-{half_w}-(W-2*{half_w})*{p})", "H/2"
            elif clip.motion == "pan_down":
                cx, cy = "W/2", f"({half_h}+(H-2*{half_h})*{p})"
            else:  # pan_up
                cx, cy = "W/2", f"(H-{half_h}-(H-2*{half_h})*{p})"
            return _window(f"{cx}-{half_w}", f"{cx}+{half_w}", f"{cy}-{half_h}", f"{cy}+{half_h}")
        if clip.motion == "shake":
            # the centre jiggles within the room the zoom leaves, and settles within SHAKE_MS
            frames = max(1, round(SHAKE_MS * fps / 1000))
            decay = f"max(0,1-on/{frames})"
            half_w, half_h = f"W/2/{SHAKE_ZOOM:g}", f"H/2/{SHAKE_ZOOM:g}"
            cx = f"(W/2+0.03*W*sin(2*PI*12*on/{fps})*{decay})"
            cy = f"(H/2+0.02*H*cos(2*PI*9*on/{fps})*{decay})"
            return _window(f"{cx}-{half_w}", f"{cx}+{half_w}", f"{cy}-{half_h}", f"{cy}+{half_h}")
        gain = FOCUS_ZOOM_GAIN if clip.focus is not None else ZOOM_GAIN
        freeze = freeze_plan(clip.duration_ms, fps) if clip.motion == "freeze_push" else None
        pre = post = ""
        if clip.motion == "zoom_in":
            zoom = f"1+{gain:g}*on/{last}"
        elif clip.motion == "zoom_out":
            # `perspective` counts `on` from 1, so `on - 1` is the 0-based frame; clamping and
            # writing `1 + gain * (1 - p)` guarantees `zoom >= 1.0` at every frame (including the
            # last frame and any extra padded frame, without float `1.15 - 0.15 < 1` underflow
            # that would invert `clip()` bounds when a focus is set).
            zoom = f"1+{gain:g}*(1-min(max(on-1,0)/{last},1))"
        elif freeze is not None:
            # Hold the clip's frame `held` for the rest of its slot (`loop` with size=1 repeats
            # the frame BEFORE `start`, so start = held + 1; pinned by a frame test), cut the
            # stream back to the slot, then push in with an ease-out cubic from that frame on.
            # FFmpeg's `perspective` counts `on` from 1: the frame index is `on-1`.
            held, travel = freeze
            repeats = max(1, round(length_ms * fps / 1000) - held)
            pre = (
                f",loop=loop={repeats}:size=1:start={held + 1},"
                f"trim=duration={_seconds(length_ms)},setpts=PTS-STARTPTS"
            )
            p = f"clip((max(on-1,0)-{held})/{travel},0,1)"
            zoom = f"1+{FREEZE_PUSH_ZOOM - 1:g}*(1-(1-{p})*(1-{p})*(1-{p}))"
        elif clip.motion == "rack_focus":
            # blurred at the start and in focus after 0.73 s; the 6 % zoom settles with it
            settle = max(1, round((RACK_SECONDS + RACK_ZOOM_EXTRA_S) * fps))
            pre = _rack_blur(size[0], fps)
            zoom = f"1+{RACK_ZOOM - 1:.2g}*pow(1-clip(max(on-1,0)/{settle},0,1),2)"
        elif clip.motion == "shutter" and (shutter := shutter_plan(clip.duration_ms, fps)):
            # Frame `live` is held `hold` frames (`loop`, size=1, repeats the frame before `start`:
            # `hold - 1` repeats), the clip plays on from the next frame and is cut back to its
            # length (no more of the source is read). Flash over the first held frames, push
            # SHUTTER_ZOOM -> 1 (ease-out), a white border from the third held frame on.
            live, hold, push = shutter
            frame_no = "max(on-1,0)"
            during = f"between({frame_no},{live},{live + hold - 1})"
            pre = (
                f",loop=loop={hold - 1}:size=1:start={live + 1},"
                f"trim=duration={_seconds(length_ms)},setpts=PTS-STARTPTS"
            )
            zoom = (
                f"1+{SHUTTER_ZOOM - 1:.2g}*pow(1-clip(({frame_no}-{live})/{push},0,1),2)*{during}"
            )
            border = max(1, round(SHUTTER_BORDER * size[0] / 1080))
            post = (
                f",drawbox=x=0:y=0:w=iw:h=ih:color=white:t={border}:"
                f"enable='between(n,{live + SHUTTER_BORDER_FROM},{live + hold - 1})'"
            )
            for step, opacity in enumerate(SHUTTER_FLASH):
                post += (
                    f",drawbox=x=0:y=0:w=iw:h=ih:color=white@{opacity:g}:t=fill:"
                    f"enable='between(n,{live + step},{live + step})'"
                )
        else:  # push_in
            frames = max(1, round(PUSH_IN_MS * fps / 1000))
            zoom = f"1+{gain:g}*min(on/{frames},1)"
        # The source corners sent to the output corners: a window 1/zoom of the frame (centred, or
        # aimed at the focus), sampled sub-pixel (bicubic) per frame. `zoompan` snapped its window
        # to whole (chroma) pixels, so a slow zoom visibly stepped back and forth; same size, one
        # frame per frame.
        half_w, half_h = f"W/2/({zoom})", f"H/2/({zoom})"
        if clip.focus is None:
            cx, cy = "W/2", "H/2"
        else:
            # Aimed at the dish: the window keeps its size and its centre moves toward the focus,
            # clamped so the window stays inside the frame. At zoom 1 the clamp leaves only the
            # frame centre, so the move grows with the zoom and no black edge can appear.
            cx = f"clip({clip.focus.x:.3f}*W,{half_w},W-{half_w})"
            cy = f"clip({clip.focus.y:.3f}*H,{half_h},H-{half_h})"
        left, right = f"{cx}-{half_w}", f"{cx}+{half_w}"
        top, bottom = f"{cy}-{half_h}", f"{cy}+{half_h}"
        return pre + _window(left, right, top, bottom) + post

    def _panel_stack(
        self,
        index: int,
        clip: VideoClip,
        length: int,
        window: _Window,
        panel_inputs: Mapping[tuple[int, int], int],
        panel_windows: Mapping[tuple[int, int], _Window],
        labels: Sequence[PanelLabel],
        profile: RenderProfile,
        fps: int,
        bloom: float = BLOOM_STRENGTH,
    ) -> tuple[list[str], list[StagedFile]]:
        """The clip's scene and its panels as `[v<index>]`: split2/split3 stack them (`vstack`,
        each 1/rows of the frame); side2 puts the two side by side (`hstack`); grid4 is a 2x2
        grid (`xstack`, the scene top-left). A panel lasts as long as its clip; with a soft
        transition it holds its last frame for the (rendered) overlap: a panel is never read past
        its own source_out, nor outside its scene's readable bounds (`panel_windows`)."""
        rows = 1 + len(clip.panels)
        if clip.layout == "side2":
            size = (profile.width // 2, profile.height)
            join = "hstack=inputs=2"
        elif clip.layout == "grid4":
            size = (profile.width // 2, profile.height // 2)
            join = "xstack=inputs=4:layout=0_0|w0_0|0_h0|w0_h0"
        else:
            size = (profile.width, profile.height // rows)
            join = f"vstack=inputs={rows}"
        grade = self.settings.render_finish_grade
        chains = [
            self._clip_video(
                index,
                f"v{index}p0",
                length,
                window,
                size,
                fps,
                _look(clip, length, size, index, bloom),
                grade,
            )
        ]
        for number in range(1, len(clip.panels) + 1):
            source = panel_inputs[(index, number - 1)]
            held = panel_windows[(index, number - 1)]
            chains.append(
                self._clip_video(source, f"v{index}p{number}", length, held, size, fps, "", grade)
            )
        files, draws = self._panel_labels(index, labels, profile)
        inputs = "".join(f"[v{index}p{number}]" for number in range(rows))
        chains.append(f"{inputs}{join}" + "".join(f",{d}" for d in draws) + f"[v{index}]")
        return chains, files

    def _pip(
        self,
        index: int,
        clip: VideoClip,
        length: int,
        window: _Window,
        panel_inputs: Mapping[tuple[int, int], int],
        panel_windows: Mapping[tuple[int, int], _Window],
        placed: PipPlacement,
        profile: RenderProfile,
        fps: int,
        bloom: float = BLOOM_STRENGTH,
    ) -> list[str]:
        """The clip's scene full-frame and its one panel as a small inset with a white border,
        overlaid at the corner `place_pips` chose, as `[v<index>]`. The inset lasts as long as
        the clip (it holds its last frame for a soft transition's overlap, like any panel)."""
        geo = pip_size(placed.corner, profile.scale)
        full = (profile.width, profile.height)
        border = f",pad={geo.outer_w}:{geo.outer_h}:{geo.border}:{geo.border}:color=white,setsar=1"
        grade = self.settings.render_finish_grade
        return [
            self._clip_video(
                index,
                f"v{index}p0",
                length,
                window,
                full,
                fps,
                _look(clip, length, full, index, bloom),
                grade,
            ),
            self._clip_video(
                panel_inputs[(index, 0)],
                f"v{index}p1",
                length,
                panel_windows[(index, 0)],
                (geo.inner_w, geo.inner_h),
                fps,
                "",
                grade,
                border,
            ),
            f"[v{index}p0][v{index}p1]overlay=x={geo.x}:y={geo.y}[v{index}]",
        ]

    def _polaroid(
        self,
        index: int,
        clip: VideoClip,
        length: int,
        window: _Window,
        panel_inputs: Mapping[tuple[int, int], int],
        panel_windows: Mapping[tuple[int, int], _Window],
        cards: Sequence[Card],
        profile: RenderProfile,
        fps: int,
        bloom: float = BLOOM_STRENGTH,
    ) -> list[str]:
        """The clip's scene as a blurred, darkened backdrop and its two or three panels as photo
        cards (white border, thicker at the bottom, soft shadow, a fixed tilt) laid over it one
        after another, as `[v<index>]`. Every card is its own footage, held on its last frame for
        a soft transition's overlap like any panel. The rotation happens on a transparent canvas
        (rgba) inside this one graph; the result is an ordinary full-frame yuv420p stream."""
        width, height = profile.width, profile.height
        scale = profile.scale
        look = _look(clip, length, (width, height), index, bloom)
        # shrink, blur, darken, enlarge: smooth and cheap; the look colours this backdrop only
        backdrop = (
            f",scale={even(width / BACKDROP_SHRINK)}:{even(height / BACKDROP_SHRINK)}:flags=area,"
            f"gblur=sigma={BACKDROP_SIGMA},"
            f"eq=brightness={BACKDROP_BRIGHTNESS}:saturation={BACKDROP_SATURATION},"
            f"scale={width}:{height}:flags=bicubic,setsar=1,format=yuv420p{look}"
        )
        chains = [
            self._clip_video(index, f"v{index}p0", length, window, (width, height), fps, backdrop)
        ]
        step, fade = card_entrance(length)
        drop = max(1, round(CARD_DROP * scale))
        below = f"v{index}p0"
        for number, card in enumerate(cards, 1):
            size = card_size(card, scale)
            name = f"v{index}"
            border = (
                f",pad={size.outer_w}:{size.outer_h}:{size.border}:{size.border}:color=white,"
                "setsar=1"
            )
            chains.append(
                self._clip_video(
                    panel_inputs[(index, number - 1)],
                    f"{name}p{number}",
                    length,
                    panel_windows[(index, number - 1)],
                    (size.inner_w, size.inner_h),
                    fps,
                    "",
                    self.settings.render_finish_grade,
                    border,
                )
            )
            canvas = f"{size.canvas_w}:{size.canvas_h}"
            angle = f"{math.radians(card.angle):.5f}"
            start, appear = _seconds(step * number), _seconds(fade)
            chains += [
                f"[{name}p{number}]format=rgba,split=2[{name}a{number}][{name}b{number}]",
                f"[{name}b{number}]colorchannelmixer=rr=0:gg=0:bb=0:aa={CARD_SHADOW_ALPHA},"
                f"pad={canvas}:{size.margin + size.shadow_x}:{size.margin + size.shadow_y}:"
                f"color=black@0,boxblur={size.blur}:2,format=rgba[{name}s{number}]",
                f"[{name}a{number}]pad={canvas}:{size.margin}:{size.margin}:color=black@0"
                f"[{name}f{number}]",
                f"[{name}s{number}][{name}f{number}]overlay=format=auto,format=rgba,"
                f"rotate=a={angle}:ow=rotw({angle}):oh=roth({angle}):c=black@0,"
                f"fade=t=in:st={start}:d={appear}:alpha=1[{name}k{number}]",
            ]
            last = number == len(cards)
            ease = f"pow(max(0,min(1,1-(t-{start})/{appear})),2)"
            chains.append(
                f"[{below}][{name}k{number}]overlay=x='{size.x}-overlay_w/2':"
                f"y='{size.y}-overlay_h/2-{drop}*{ease}'"
                + (",format=yuv420p,setsar=1" if last else "")
                + f"[{name if last else f'{name}o{number}'}]"
            )
            below = f"{name}o{number}"
        return chains

    @staticmethod
    def _panel_labels(
        index: int, labels: Sequence[PanelLabel], profile: RenderProfile
    ) -> tuple[list[StagedFile], list[str]]:
        """The drawn labels of clip `index`, where `place_panel_labels` put them."""
        scale = profile.scale
        padding = max(1, round(BOX_PADDING * scale))
        files: list[StagedFile] = []
        draws: list[str] = []
        for label in labels:
            layout = label.layout
            if layout is None:
                continue  # no free place: left out (warned in `_place_labels`)
            name = f"label_{index:02d}_{label.panel}.txt"
            files.append(StagedFile(name, text=layout.file_text))
            draws.append(
                f"drawtext=fontfile={FONT_NAME}:textfile={name}:expansion=none:"
                f"fontsize={max(8, round(layout.font_size * scale))}:fontcolor=white:"
                f"borderw={max(1, round(3 * scale))}:bordercolor=black@0.85:"
                f"box=1:boxcolor=black@0.4:boxborderw={padding}:text_align=center:"
                f"x=(w-text_w)/2:y={round((layout.top + BOX_PADDING) * scale)}"
            )
        return files, draws

    @staticmethod
    def _with_font(
        staged: tuple[StagedFile, ...], assets: RenderAssets, needed: bool
    ) -> tuple[StagedFile, ...]:
        """Panel labels (and the end card) read `font.ttf` too, even without any overlay."""
        if not needed or any(item.name == FONT_NAME for item in staged):
            return staged
        if assets.font is None:
            raise FilterGraphError("no font with Vietnamese support was found for on-screen text")
        return (StagedFile(FONT_NAME, copy_from=assets.font), *staged)

    def _card_layout(
        self, card: EndCardContent, assets: RenderAssets, warnings: list[str]
    ) -> EndCardLayout | None:
        """The card as planned (`plan_end_card` drops the map first); if it still does not fit,
        the card without its invitation (it may be the script's CTA); else no card and a
        warning. A card never fails the render."""
        if assets.font is None:
            raise FilterGraphError("no font with Vietnamese support was found for the end card")
        layouter = self.layouter_for(assets.font)
        layout = plan_end_card(card, layouter)
        if layout.fits:
            return self._map_dropped(layout, warnings)
        problems = "; ".join(layout.problems)
        if card.invite:
            shorter = plan_end_card(replace(card, invite=None), layouter)
            if shorter.fits:
                message = (
                    f"end_card_invite_dropped: the invitation does not fit the end card "
                    f"({problems}); the card goes without it"
                )
                logger.warning(message)
                warnings.append(message)
                return self._map_dropped(shorter, warnings)
        message = (
            f"end_card_skipped: the end card does not fit the safe zone ({problems}); "
            "the video ends with the script"
        )
        logger.warning(message)
        warnings.append(message)
        return None

    @staticmethod
    def _map_dropped(layout: EndCardLayout, warnings: list[str]) -> EndCardLayout:
        if layout.map_dropped:
            message = (
                "end_card_map_dropped: the restaurant details leave no room for the map; "
                "the end card goes without it"
            )
            logger.warning(message)
            warnings.append(message)
        return layout

    def _numerals(
        self,
        clips: Sequence[VideoClip],
        assets: RenderAssets,
        profile: RenderProfile,
        fps: int,
        body: int,
    ) -> tuple[list[str], str, list[StagedFile]]:
        """The big numeral of every clip that carries one (`VideoClip.numeral` 1-9 on a
        single-layout clip that leaves at least NUMERAL_MIN_LIFE_MS of video), as chains that
        overlay each digit on the joined picture at the clip's start:
        `(chains, last label, staged digits)`.
        The label is `vjoin` (and the rest empty) when there is none, so such a timeline keeps its
        graph. A numeral that cannot be drawn is left out, never an error."""
        if assets.font is None:
            return [], "vjoin", []
        scale = profile.scale
        left = max(SAFE_ZONE.left, SAFE_ZONE.right)
        top = SAFE_ZONE.top
        canvas = (
            f"{round((REF_WIDTH - 2 * left) * scale)}x"
            f"{round((REF_HEIGHT - SAFE_ZONE.bottom - top) * scale)}"
        )
        measure = self.layouter_for(assets.font).measure
        chains: list[str] = []
        files: list[StagedFile] = []
        head = "vjoin"
        for index, clip in enumerate(clips):
            window = _numeral_window(clip, body)
            digit = clip.numeral
            if window is None or digit is None:
                continue
            start = window[0]
            life = window[1] - window[0]
            name = f"numeral_{index:02d}.txt"
            files.append(StagedFile(name, text=str(digit)))
            spot = None if clip.placements is None else clip.placements.get("numeral")
            frame = canvas
            at = f"x={round(left * scale)}:y={round(top * scale)}"
            turn = ""
            if spot is None:
                size = numeral_font_size(measure, digit) * scale
            else:  # put there by a person: a frame-size canvas, centred on the digit, turned
                k, (cx, cy) = _numeral_spot(measure, digit, spot)
                size = numeral_font_size(measure, digit) * k * scale
                width, height = round(REF_WIDTH * scale), round(REF_HEIGHT * scale)
                frame = f"{width}x{height}"
                at = f"x={round(cx * scale - width / 2)}:y={round(cy * scale - height / 2)}"
                if spot.rotation:
                    turn = f"rotate=a={math.radians(spot.rotation):.6f}:ow=iw:oh=ih:c=black@0,"
            shrink = f"(1-clip(t/{_seconds(NUMERAL_SHRINK_MS)},0,1))"
            grow = f"(1+{_num(NUMERAL_FROM - 1)}*{shrink}*{shrink}*{shrink})"
            # the fades scale the alpha channel only (`fade alpha=1`): drawtext's own `alpha` would
            # darken the colour as well as thin the coverage on a transparent canvas (twice over)
            fades = (
                f"fade=t=in:st=0:d={_seconds(NUMERAL_FADE_IN_MS)}:alpha=1,"
                f"fade=t=out:st={_seconds(life - NUMERAL_FADE_OUT_MS)}:"
                f"d={_seconds(NUMERAL_FADE_OUT_MS)}:alpha=1"
            )
            parts = (f"n{index}a", f"n{index}b", f"n{index}c")
            chains.append(
                f"color=c=black@0:s={frame}:r={fps}:d={_seconds(life)},format=rgba,"
                f"drawtext=fontfile={FONT_NAME}:textfile={name}:expansion=none:"
                f"fontsize='max(8,round({_num(size)}*{grow}))':fontcolor={ACCENT_COLOR}:"
                f"borderw={max(1, round(NUMERAL_BORDER * scale))}:bordercolor=black@0.85:"
                f"x='(w-text_w)/2':y='(h-text_h)/2',"
                f"split={len(parts)}" + "".join(f"[{part}]" for part in parts)
            )
            # sharpen in stages: each blurred stage is a slice of the digit's life, then sharp
            for part, (first, last, sigma) in zip(parts, NUMERAL_BLUR, strict=False):
                cut = (
                    f"trim=duration={_seconds(last)}"
                    if first == 0
                    else f"trim=start={_seconds(first)}:end={_seconds(last)}"
                )
                chains.append(
                    f"[{part}]gblur=sigma={_num(sigma * scale)},{cut},setpts=PTS-STARTPTS[{part}2]"
                )
            sharp = NUMERAL_BLUR[-1][1]
            chains.append(
                f"[{parts[-1]}]trim=start={_seconds(sharp)},setpts=PTS-STARTPTS[{parts[-1]}2]"
            )
            joined = "".join(f"[{part}2]" for part in parts)
            chains.append(
                f"{joined}concat=n={len(parts)}:v=1:a=0,{fades},"
                f"setpts=PTS+{_seconds(start)}/TB,{turn}format=rgba[num{index}]"
            )
            chains.append(
                f"[{head}][num{index}]overlay={at}:"
                f"eof_action=pass:format=auto,format=yuv420p[vn{index}]"
            )
            head = f"vn{index}"
        return chains, head, files

    def _place_stickers(
        self,
        draft: TimelineDraft,
        assets: RenderAssets,
        body: int,
        warnings: list[str],
        extra_blockers: Sequence[tuple[int, int, Rect]] = (),
    ) -> list[_StickerPlan]:
        """The stickers to draw: each single-layout clip with a `sticker` that has at least
        STICKER_MIN_LIFE_MS to live (else silently none), in the first corner of `corner_rects`
        that no text box, numeral or glass tag on screen meets while it is up (text boxes widened by
        STICKER_REACH for the text animations). No picture file, or no free corner: left out with
        a warning, never an error."""
        timeline = draft.timeline
        clips = timeline.tracks.video
        if not any(clip.sticker != "none" and clip.layout == "single" for clip in clips):
            return []
        layouter = self.layouter_for(assets.font)
        blockers = [
            (on, off, widened(box.left, box.top, box.width, box.height))
            for on, off, box in _text_windows(timeline, layouter, self.settings.render_text_looks)
        ]
        for clip in clips:
            window = _numeral_window(clip, body)
            if window is not None and clip.numeral is not None:
                blockers.append((*window, numeral_rect(layouter.measure, clip)))
        blockers += extra_blockers  # glass tags
        placed: list[_StickerPlan] = []
        rects = corner_rects()
        for index, clip in enumerate(clips):
            if clip.sticker == "none" or clip.layout != "single":
                continue
            own = _numeral_window(clip, body)
            timing = sticker_timing(
                clip.timeline_in_ms, clip.duration_ms, own[1] if own is not None else None
            )
            if timing is None:
                continue
            path = sticker_path(clip.sticker)
            if not path.is_file():
                message = f"sticker_skipped: clip {index} has no picture file for {clip.sticker!r}"
                logger.warning(message)
                warnings.append(message)
                continue
            spot = None if clip.placements is None else clip.placements.get("sticker")
            if spot is not None:  # put there by a person: where they said, inside the safe zone
                side = sticker_extent(spot.rotation, spot.scale)
                centre = clamp_centre(spot.x * REF_WIDTH, spot.y * REF_HEIGHT, side, side)
                placed.append(
                    _StickerPlan(
                        index, clip.sticker, path, centre, timing, spot.rotation, spot.scale, True
                    )
                )
                continue
            corner = free_corner(timing, blockers)
            if corner is None:
                message = f"sticker_skipped: clip {index} has no free corner"
                logger.warning(message)
                warnings.append(message)
                continue
            rect = rects[corner]
            centre = (rect.x + rect.w / 2, rect.y + rect.h / 2)
            placed.append(
                _StickerPlan(index, clip.sticker, path, centre, timing, sticker_tilt(index))
            )
        return placed

    @staticmethod
    def _upright(what: str, warnings: list[str]) -> None:
        """Warn that a placed effect cannot be turned (a frosted-glass tag and the checklist are
        drawn upright): `effect_rotation_ignored`."""
        message = f"effect_rotation_ignored: {what} is drawn upright; its turn is not used"
        logger.warning(message)
        warnings.append(message)

    def _place_checklist(
        self,
        draft: TimelineDraft,
        assets: RenderAssets,
        body: int,
        warnings: list[str],
        labels: Sequence[PanelLabel],
    ) -> ChecklistPlan | None:
        """The dish checklist to draw: the lines are the clips with a `tick` (put there by
        `apply_checklist`), in time order, each named by the dish the timeline verified for the
        clip. It is up from the first of those clips until the end of the item beat of the last
        (else of that clip) and at least CHECK_HOLD_MS after the last tick, in the first place of
        `checklist_candidates` that no text box, numeral or panel label meets meanwhile.
        Fewer than three lines, a dish with no verified name, a name too long, or no free place:
        left out with a `checklist_skipped` warning, never an error."""
        timeline = draft.timeline
        clips = timeline.tracks.video
        ticked = [index for index, clip in enumerate(clips) if clip.tick is not None]
        if not ticked:
            return None
        names = dish_names_by_clip(timeline)
        reason = ""
        if assets.font is None:
            reason = "there is no font for the names"
        elif len(ticked) < CHECKLIST_MIN_DISHES:
            reason = f"it has only {len(ticked)} lines"
        elif any(index not in names or clips[index].layout != "single" for index in ticked):
            bad = next(i for i in ticked if i not in names or clips[i].layout != "single")
            reason = f"clip {bad} has no verified dish name on a single clip"
        if reason:
            message = f"checklist_skipped: {reason}"
            logger.warning(message)
            warnings.append(message)
            return None
        layouter = self.layouter_for(assets.font)
        lines = [names[index] for index in ticked]
        fit = fit_checklist(lines, layouter.measure)
        rows = tuple(
            ChecklistRow(
                index,
                names[index],
                checklist_tick_time(clips[index].timeline_in_ms, clips[index].duration_ms),
            )
            for index in ticked
        )
        last = clips[ticked[-1]]
        end = last.timeline_in_ms + last.duration_ms
        for beat in draft.beats:
            if beat.role == "item" and last.scene_id in beat.scene_ids:
                end = max(end, beat.end_ms)
        on = clips[ticked[0]].timeline_in_ms
        off = max(min(end, body), rows[-1].tick_ms + CHECK_HOLD_MS)
        if fit is None:
            reason = "a dish name is too long for the list"
        else:
            size, width, height = fit
            blockers = [
                (a, b, widened(box.left, box.top, box.width, box.height))
                for a, b, box in _text_windows(timeline, layouter, self.settings.render_text_looks)
            ]
            for clip in clips:
                window = _numeral_window(clip, body)
                if window is not None and clip.numeral is not None:
                    ink = numeral_rect(layouter.measure, clip)
                    grown_w, grown_h = ink.w * CHECK_NUMERAL_GROWTH, ink.h * CHECK_NUMERAL_GROWTH
                    # the digit still settles from a bigger size at the start: keep clear of that
                    blockers.append(
                        (
                            *window,
                            Rect(
                                math.floor(ink.x + (ink.w - grown_w) / 2),
                                math.floor(ink.y + (ink.h - grown_h) / 2),
                                math.ceil(grown_w),
                                math.ceil(grown_h),
                            ),
                        )
                    )
            for label in labels:
                if label.layout is not None:
                    box = label.layout
                    clip = clips[label.clip]
                    blockers.append(
                        (
                            clip.timeline_in_ms,
                            clip.timeline_in_ms + clip.duration_ms,
                            widened(box.left, box.top, box.width, box.height),
                        )
                    )
            at = timeline.checklist_at
            if at is not None:  # where a person put it: its centre and size, no search
                inner = REF_WIDTH - 2 * max(SAFE_ZONE.left, SAFE_ZONE.right)
                # as big as asked, never under the readable 48 px nor wider than the safe zone
                k = min(max(at.scale, MIN_READABLE_SIZE / size), inner / width)
                wide, high = width * k, height * k
                cx, cy = clamp_centre(at.x * REF_WIDTH, at.y * REF_HEIGHT, wide, high)
                spot_rect = Rect(
                    round(cx - wide / 2), round(cy - high / 2), round(wide), round(high)
                )
                if at.rotation:
                    self._upright("the checklist", warnings)
                return ChecklistPlan(rows, round(size * k), spot_rect, on, off, k)
            rect = free_place(checklist_candidates(width, height), on, off, blockers)
            if rect is not None:
                return ChecklistPlan(rows, size, rect, on, off)
            reason = "no free place for the list"
        message = f"checklist_skipped: {reason}"
        logger.warning(message)
        warnings.append(message)
        return None

    def _place_glass_tags(
        self,
        draft: TimelineDraft,
        assets: RenderAssets,
        body: int,
        warnings: list[str],
        extra_blockers: Sequence[tuple[int, int, Rect]] = (),
    ) -> list[GlassTagPlan]:
        """The glass tags to draw: each single-layout clip with `glass_tag` whose dish the timeline
        verified (`dish_names_by_clip`), with at least GLASS_MIN_LIFE_MS to live, in the first place
        of `glass_candidates` that no text box (widened for the text animations), numeral, earlier
        tag or the checklist on screen meets while it is up. Anything else is left out with a
        `glass_tag_skipped` warning, never an error."""
        timeline = draft.timeline
        clips = timeline.tracks.video
        if not any(clip.glass_tag for clip in clips):
            return []
        names = dish_names_by_clip(timeline)
        layouter = self.layouter_for(assets.font)
        blockers = [
            (on, off, widened(box.left, box.top, box.width, box.height))
            for on, off, box in _text_windows(timeline, layouter, self.settings.render_text_looks)
        ]
        for clip in clips:
            window = _numeral_window(clip, body)
            if window is not None and clip.numeral is not None:
                blockers.append((*window, numeral_rect(layouter.measure, clip)))
        blockers += extra_blockers  # the checklist
        placed: list[GlassTagPlan] = []
        for index, clip in enumerate(clips):
            if not clip.glass_tag:
                continue
            plan, reason = None, ""
            own = _numeral_window(clip, body)
            timing = glass_timing(
                clip.timeline_in_ms, clip.duration_ms, own[1] if own is not None else None
            )
            spot = None if clip.placements is None else clip.placements.get("glass_tag")
            fit = None
            if index in names:
                fit = fit_glass_text(
                    names[index], layouter.measure, 1.0 if spot is None else spot.scale
                )
                if fit is None and spot is not None:  # too big for the safe width at that scale
                    fit = fit_glass_text(names[index], layouter.measure)
            if assets.font is None:
                reason = "has no font for the name"
            elif clip.layout != "single":
                reason = "is not a single clip"
            elif index not in names:
                reason = "has no verified dish name"
            elif timing is None:
                reason = "is too short for a tag"
            elif fit is None:
                reason = "has a dish name that does not fit a tag"
            else:
                lines, size, width, height = fit
                on, life = timing
                if spot is not None:  # where a person put it: no search for a free place
                    cx, cy = clamp_centre(spot.x * REF_WIDTH, spot.y * REF_HEIGHT, width, height)
                    found: Rect | None = Rect(
                        round(cx - width / 2), round(cy - height / 2), width, height
                    )
                    if spot.rotation:
                        self._upright(f"clip {index} glass_tag", warnings)
                else:
                    found = free_place(glass_candidates(width, height), on, on + life, blockers)
                if found is None:
                    reason = "has no free place for a tag"
                else:
                    plan = GlassTagPlan(index, lines, size, found, on, life)
            if plan is None:
                message = f"glass_tag_skipped: clip {index} {reason}"
                logger.warning(message)
                warnings.append(message)
                continue
            placed.append(plan)
            blockers.append((plan.on_ms, plan.on_ms + plan.life_ms, _glass_reach(plan)))
        return placed

    @staticmethod
    def _steam_off(clips: Sequence[VideoClip], warnings: list[str]) -> list[SteamPlan]:
        """Steam is turned off (`Settings.render_steam`, dropped): a
        draft that still carries `steam` is rendered without it, with one `steam_skipped` warning
        per clip, never an error (the editor's house rules drop it with `steam_not_in_format`)."""
        for index, clip in enumerate(clips):
            if clip.steam:
                message = f"steam_skipped: clip {index} steam is turned off"
                logger.warning(message)
                warnings.append(message)
        return []

    @staticmethod
    def _place_steam(
        clips: Sequence[VideoClip],
        warnings: list[str],
        lid_scenes: frozenset[str] = frozenset(),
        anchors: Mapping[str, tuple[float, float]] | None = None,
        motions: Mapping[int, float] | None = None,
    ) -> list[SteamPlan]:
        """The steam to draw: each clip with `steam` that is single-layout and at least
        STEAM_MIN_MS long (above its focus, `overlays.steam_rect`; with `anchors`, the place the
        scene's regions give for steam comes before the clip's focus), starting at the clip's
        `steam_open_ms` when it has one. A clip of a scene in `lid_scenes` (a pot the lid detector
        could not vouch for) draws none without that moment, and a clip whose shot moves more than
        STEAM_MAX_CAMERA_MOTION (`motions`) none at all. Any other is left out with a
        `steam_skipped` warning, never an error."""
        placed: list[SteamPlan] = []
        for index, clip in enumerate(clips):
            if not clip.steam:
                continue
            if clip.steam_open_ms is None and clip.scene_id in lid_scenes:
                message = f"steam_skipped: clip {index} {STEAM_NEEDS_LID_TIME}"
                logger.warning(message)
                warnings.append(message)
                continue
            if (moving := camera_moves(motions, index)) is not None:
                message = f"steam_skipped: clip {index} {moving}"
                logger.warning(message)
                warnings.append(message)
                continue
            timing = (
                steam_timing(clip.timeline_in_ms, clip.duration_ms, clip.steam_open_ms)
                if clip.layout == "single"
                else None
            )
            if timing is None:
                reason = "is not a single clip" if clip.layout != "single" else "is too short"
                if clip.layout == "single" and clip.duration_ms >= STEAM_MIN_MS:
                    reason = "has too little left after the lid comes off"
                message = f"steam_skipped: clip {index} {reason} for steam"
                logger.warning(message)
                warnings.append(message)
                continue
            spot = None if clip.placements is None else clip.placements.get("steam")
            if spot is not None:  # put there by a person: its centre, size and turn
                rect = placed_steam_rect(spot.x * REF_WIDTH, spot.y * REF_HEIGHT, spot.scale)
                placed.append(
                    SteamPlan(
                        index, rect, timing[0], timing[1], 3 + 7 * index, spot.scale, spot.rotation
                    )
                )
                continue
            focus = None if clip.focus is None else (clip.focus.x, clip.focus.y)
            if anchors is not None and clip.scene_id in anchors:
                focus = anchors[clip.scene_id]  # R3: over the pot's mouth or the dish
            placed.append(SteamPlan(index, steam_rect(focus), timing[0], timing[1], 3 + 7 * index))
        return placed

    @staticmethod
    def _sticker_chains(
        stickers: Sequence[_StickerPlan],
        inputs: Mapping[int, int],
        profile: RenderProfile,
        fps: int,
        head: str,
    ) -> tuple[list[str], str]:
        """Each sticker as chains that overlay its picture on `head` and return the last label.
        The PNG (looped from its one frame, `fps`) is rotated on a transparent square canvas
        by `a(t)` (arrives STICKER_TILT_FROM degrees round, settles in STICKER_POP_MS), scaled per
        frame to `w(t)` (`eval=frame`: pops from STICKER_POP_FROM with a back-out overshoot,
        shrinks to STICKER_OUT_SCALE over the last STICKER_OUT_MS), faded in and out on its alpha
        channel and shifted to its onset on the timeline; `overlay` centres whatever size the
        frame has on the corner's centre and passes the picture through when the sticker ends."""
        scale = profile.scale
        chains: list[str] = []
        for sticker in stickers:
            canvas = rotated_canvas(
                max(abs(sticker.tilt), abs(sticker.tilt + STICKER_TILT_FROM))
                if sticker.placed
                else STICKER_TILT + STICKER_TILT_FROM
            )
            base = STICKER_SIZE * scale * sticker.size * canvas / STICKER_SOURCE_PX
            life = sticker.timing.life_ms
            q = f"(clip(t/{_seconds(STICKER_POP_MS)},0,1)-1)"
            pop = (
                f"(1+{_num(1 - STICKER_POP_FROM)}*{q}*{q}*"
                f"({_num(STICKER_BACK + 1)}*{q}+{_num(STICKER_BACK)}))"
            )
            leave = (
                f"(1-{_num(1 - STICKER_OUT_SCALE)}*"
                f"clip((t-{_seconds(life - STICKER_OUT_MS)})/{_seconds(STICKER_OUT_MS)},0,1))"
            )
            width = f"max(2,trunc({base:.4f}*{pop}*{leave}/2)*2)"
            angle = (
                f"{math.radians(sticker.tilt):.6f}+{math.radians(STICKER_TILT_FROM):.6f}*"
                f"pow(1-clip(t/{_seconds(STICKER_POP_MS)},0,1),3)"
            )
            number = sticker.clip
            chains.append(
                f"[{inputs[number]}:v:0]format=rgba,loop=loop={math.ceil(life / 1000 * 50) + 5}:"
                f"size=1,trim=duration={_seconds(life)},fps={fps},setpts=PTS-STARTPTS,"
                f"rotate=a='{angle}':ow={canvas}:oh={canvas}:c=black@0,"
                f"scale=w='{width}':h='{width}':eval=frame:flags=lanczos,"
                f"fade=t=in:st=0:d={_seconds(STICKER_FADE_IN_MS)}:alpha=1,"
                f"fade=t=out:st={_seconds(life - STICKER_OUT_MS)}:d={_seconds(STICKER_OUT_MS)}:"
                f"alpha=1,setpts=PTS+{_seconds(sticker.timing.on_ms)}/TB,format=rgba[stk{number}]"
            )
            cx, cy = round(sticker.centre[0] * scale), round(sticker.centre[1] * scale)
            chains.append(
                f"[{head}][stk{number}]overlay=x='{cx}-overlay_w/2':y='{cy}-overlay_h/2':"
                f"eof_action=pass:format=auto,format=yuv420p[vs{number}]"
            )
            head = f"vs{number}"
        return chains, head

    @staticmethod
    def _end_card(
        layout: EndCardLayout, profile: RenderProfile, fps: int, map_index: int
    ) -> tuple[list[str], list[StagedFile]]:
        """The 2.5 s card as `[vcard]`: background, its lines, the map (if any) overlaid."""
        scale = profile.scale
        files: list[StagedFile] = []
        draws: list[str] = []
        for number, line in enumerate(layout.texts):
            name = f"card_{number:02d}.txt"
            files.append(StagedFile(name, text=line.layout.file_text))
            draws.append(
                f"drawtext=fontfile={FONT_NAME}:textfile={name}:expansion=none:"
                f"fontsize={max(8, round(line.layout.font_size * scale))}:"
                f"fontcolor={line.color}:text_align=center:x=(w-text_w)/2:"
                f"y={round((line.layout.top + BOX_PADDING) * scale)}"
            )
        card = (
            f"color=c={CARD_BACKGROUND}:s={profile.width}x{profile.height}:r={fps}:"
            f"d={_seconds(END_CARD_MS)},format=yuv420p,setsar=1"
            + "".join(f",{draw}" for draw in draws)
        )
        # `fade` starts from black unless told a colour: start from the card's own, so no black
        # frame exists (technical QC flags black stretches)
        fade = f"fade=t=in:st=0:d={_seconds(CARD_FADE_MS)}:color={CARD_BACKGROUND}"
        image = layout.image
        if image is None or map_index < 0:
            return [f"{card},{fade}[vcard]"], files
        return [
            f"{card}[cardtext]",
            f"[{map_index}:v:0]scale={round(image.width * scale)}:{round(image.height * scale)}:"
            "force_original_aspect_ratio=decrease:force_divisible_by=2,format=yuv420p,"
            "setsar=1[cardmap]",
            f"[cardtext][cardmap]overlay=x=(W-w)/2:y={round(image.top * scale)}:"
            f"eof_action=repeat,format=yuv420p,{fade}[vcard]",
        ], files

    @staticmethod
    def _clip_audio(
        index: int, length_ms: int, asset: ClipAsset, head_ms: int = 0, *, silent: bool = False
    ) -> str:
        """The clip's own sound over `length_ms`. `head_ms`: the picture holds its first frame that
        long (the scene's edge guard), so the sound, read from the same later position, is delayed
        by it and stays with the frames it belongs to. `silent`: the picture is re-timed
        (speed_ramp, boomerang), so its sound would not match it: silence of the same length."""
        length = _seconds(length_ms)
        if asset.has_audio and not silent:
            delay = f"adelay={head_ms}:all=1," if head_ms else ""
            return (
                f"[{index}:a:0]aresample={AUDIO_RATE},"
                f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"{delay}apad=whole_dur={length},atrim=duration={length},asetpts=PTS-STARTPTS[a{index}]"
            )
        return (
            f"anullsrc=r={AUDIO_RATE}:cl=stereo:d={length},aformat=sample_fmts=fltp,"
            f"asetpts=PTS-STARTPTS[a{index}]"
        )

    @staticmethod
    def _join(
        clips: list[VideoClip],
        lengths: list[int],
        overlaps: list[int],
        fps: int,
        *,
        with_audio: bool = True,
        joins: Sequence[TransitionJoin] | None = None,
        size: tuple[int, int] = (REF_WIDTH, REF_HEIGHT),
        drawn: Mapping[int, tuple[Site, int]] | None = None,
    ) -> list[str]:
        """Join the clips (each `lengths[i]` long: planned length + overlap with the next one), so
        clip i starts at its planned time; `with_audio=False` joins the picture only. `joins`
        (`transition_joins`): how each boundary is drawn, a custom transition by its own chain
        (`_custom_chains`); without them every overlap is an xfade named after the clip. `drawn`
        (clip -> its 3D site and the input of the rendered segment): that boundary reads it."""
        count = len(clips)
        if not any(overlaps):
            if not with_audio:
                pairs = "".join(f"[v{i}]" for i in range(count))
                return [f"{pairs}concat=n={count}:v=1:a=0[vjoin]"]
            pairs = "".join(f"[v{i}][a{i}]" for i in range(count))
            return [f"{pairs}concat=n={count}:v=1:a=1[vjoin][ajoin]"]
        chains: list[str] = []
        video, audio, length = "v0", "a0", lengths[0]
        for i in range(1, count):
            overlap = overlaps[i - 1]
            last = i == count - 1
            out_v, out_a = ("vjoin", "ajoin") if last else (f"j{i}v", f"j{i}a")
            join = joins[i - 1] if joins is not None else None
            segment = drawn.get(i - 1) if drawn else None
            if overlap and join is not None and segment is not None:
                site, source = segment
                start = _frames(length - overlap, fps)  # B's planned first frame
                chains += transition_chains(
                    f"tt{i}_", video, f"v{i}", out_v, start, site, source, fps, size
                )
                if with_audio:
                    chains.append(f"[{audio}][a{i}]acrossfade=d={_seconds(overlap)}[{out_a}]")
            elif overlap and join is not None and join.custom is not None:
                start = _frames(length - overlap, fps)  # B's planned first frame
                chains += FilterGraphBuilder._custom_chains(
                    f"ct{i}_", video, f"v{i}", out_v, start, join, join.custom, fps, size
                )
                if with_audio:
                    chains.append(f"[{audio}][a{i}]acrossfade=d={_seconds(overlap)}[{out_a}]")
            elif overlap:
                offset = _seconds(length - overlap)
                if join is not None:
                    name = join.xfade
                else:
                    name = XFADE_TRANSITIONS.get(clips[i - 1].transition_out, "fade")
                chains.append(
                    f"[{video}][v{i}]xfade=transition={name}:duration={_seconds(overlap)}:"
                    f"offset={offset},fps={fps}[{out_v}]"
                )
                if with_audio:
                    chains.append(f"[{audio}][a{i}]acrossfade=d={_seconds(overlap)}[{out_a}]")
            else:
                if with_audio:
                    chains.append(
                        f"[{video}][{audio}][v{i}][a{i}]concat=n=2:v=1:a=1[c{i}v][{out_a}]"
                    )
                else:
                    chains.append(f"[{video}][v{i}]concat=n=2:v=1:a=0[c{i}v]")
                chains.append(f"[c{i}v]fps={fps}[{out_v}]")
            video, audio = out_v, out_a
            length += lengths[i] - overlap
        return chains

    @staticmethod
    def _custom_chains(
        prefix: str,
        a: str,
        b: str,
        out: str,
        start: int,
        join: TransitionJoin,
        custom: CustomTransition,
        fps: int,
        size: tuple[int, int],
    ) -> list[str]:
        """`[a]` (the video so far) joined to `[b]` (the next clip, due at frame `start` of `[a]`)
        by `custom` (`join.custom`) into `[out]` (see `CustomTransition`): A before + the effect of
        `lead + frames + settle` frames + B after, every part from 0 (`setpts`), yuv420p, sar 1;
        the effect is forced to exactly its length (a short builder holds its last frame), so B
        after starts at its planned frame. Every label starts with `prefix` (one per boundary)."""
        lead, n, settle = join.lead, join.frames, join.settle
        total, cut = lead + n + settle, start - lead  # the effect's length, its first frame in [a]
        p = prefix
        width, height = size
        effect = custom.builder(
            ta=f"{p}ta", tb=f"{p}tb", out=f"{p}fx", lead=lead, overlap=n, settle=settle,
            width=width, height=height, fps=fps,
        )  # fmt: skip
        # 2 frames more held, then cut to the length: a part a frame or two short (rounding, a
        # builder's own resampling) never shifts what follows
        return [
            f"[{a}]split=2[{p}a0][{p}a1]",
            f"[{p}a0]trim=end_frame={cut},setpts=PTS-STARTPTS[{p}pre]",
            f"[{p}a1]trim=start_frame={cut}:end_frame={start + n},setpts=PTS-STARTPTS,"
            f"tpad=stop={settle + 2}:stop_mode=clone,trim=end_frame={total}[{p}ta]",
            f"[{b}]split=2[{p}b0][{p}b1]",
            f"[{p}b0]trim=end_frame={n + settle},setpts=PTS-STARTPTS,"
            f"tpad=start={lead}:start_mode=clone:stop=2:stop_mode=clone,trim=end_frame={total}"
            f"[{p}tb]",
            f"[{p}b1]trim=start_frame={n + settle},setpts=PTS-STARTPTS[{p}post]",
            effect,
            f"[{p}fx]format=yuv420p,setsar=1,tpad=stop=2:stop_mode=clone,trim=end_frame={total},"
            f"setpts=N/({fps}*TB)[{p}t]",
            f"[{p}pre][{p}t][{p}post]concat=n=3:v=1:a=0,fps={fps}[{out}]",
        ]

    @staticmethod
    def _time_points(durations: list[int]) -> tuple[int, ...]:
        """Middle of every clip's planned slot: the render keeps the planned times."""
        points: list[int] = []
        start = 0
        for duration in durations:
            points.append(start + duration // 2)
            start += duration
        return tuple(points)

    # ------------------------------------------------------------------ text
    def _place_by_dish(self, draft: TimelineDraft, assets: RenderAssets) -> TimelineDraft:
        """`draft` with each text look that has no position moved to the top or the bottom, away
        from the dish of the clip under it (`dish_place.place_by_dish`)."""
        moved = place_by_dish(
            draft.timeline, assets.dish_focus, solid_top=self.settings.render_solid_look_top
        )
        if not moved:
            return draft
        changed = list(draft.timeline.tracks.text)
        for index, position in moved.items():
            changed[index] = changed[index].model_copy(update={"position": position})
        tracks = draft.timeline.tracks.model_copy(update={"text": changed})
        return draft.model_copy(
            update={"timeline": draft.timeline.model_copy(update={"tracks": tracks})}
        )

    @staticmethod
    def _focus_on_dish(clips: list[VideoClip], assets: RenderAssets) -> None:
        """R3: a clip shown alone with a zoom or spotlight and no `focus` aims at the dish of its
        scene (`Scene.regions` `dish_center`) when the dish is clearly off the middle
        (`region_avoid.focus_from_dish`); `clips` is changed in place. A focus the plan gave, a
        clip with panels and a scene with no dish stay as they are."""
        for index, clip in enumerate(clips):
            if clip.focus is not None or clip.motion not in FOCUS_MOTIONS:
                continue
            if clip.layout != "single" or clip.panels:
                continue
            aim = focus_from_dish(assets.dish_focus.get(clip.scene_id))
            if aim is not None:
                clips[index] = clip.model_copy(update={"focus": Focus(x=aim[0], y=aim[1])})

    def _clear_of_regions(
        self,
        draft: TimelineDraft,
        assets: RenderAssets,
        durations: Sequence[int],
        warnings: list[str],
    ) -> TimelineDraft:
        """`draft` with each text that has no placement moved to a default position (top, middle,
        bottom) where it keeps off the dishes and the faces of the clip under it
        (`assets.region_avoid`, padded), and off the text burned into the clip too. When no
        position is free of both, it only keeps off the faces (padded, then as found); when
        that fails it stays. A text
        that still covers a face (`region_avoid.faces_under`), placed by a person or not, is
        warned (`text_over_face`); a dish is never warned. Only full-frame clips count (panels
        show them smaller); no regions under a text = that text is left as it is."""
        timeline = draft.timeline
        overlays = timeline.tracks.text
        if not overlays or assets.font is None:
            return draft
        spans = clip_spans(durations)
        shown = [clip.layout == "single" and not clip.panels for clip in timeline.tracks.video]
        per_clip = [
            assets.region_avoid.get(clip.scene_id) if alone else None
            for clip, alone in zip(timeline.tracks.video, shown, strict=True)
        ]
        burned = [
            assets.source_text.get(clip.scene_id, ()) if alone else ()
            for clip, alone in zip(timeline.tracks.video, shown, strict=True)
        ]
        layouter = self.layouter_for(assets.font)
        pack = timeline.font_pack or DEFAULT_FONT_PACK
        changed = list(overlays)
        for index, overlay in enumerate(overlays):
            around = window_regions(spans, per_clip, overlay.start_ms, overlay.end_ms)
            if around.empty:
                continue
            text = boxes_in_window(spans, burned, overlay.start_ms, overlay.end_ms)

            def bounds_at(position: str | None, overlay: TextOverlay = overlay) -> SourceBox | None:
                moved = overlay.model_copy(update={"position": position})
                box = text_box(moved, pack, True, layouter)
                return box.bounds if box.fits else None

            position: str | None = overlay.position
            if overlay.placement is None:
                tiers = [(*text, *around.dish, *around.faces)] if around.dish else []
                if around.faces:  # the faces with their margin, then the faces as found
                    tiers.append((*text, *around.faces))
                    tiers.append((*text, *around.faces_seen))
                for blocked in tiers:
                    found, clear = free_position(overlay.position, bounds_at, blocked)
                    if clear:
                        position = found
                        break
            if position != overlay.position:
                changed[index] = overlay.model_copy(update={"position": position})
                logger.info("overlay %s moves to %s: it covered a dish or a face", index, position)
            bounds = bounds_at(position)
            if bounds is not None and faces_under(bounds, around.faces_seen):
                message = f"text_over_face: overlay {index} may cover a person's face"
                logger.warning(message)
                warnings.append(message)
        if changed == list(overlays):
            return draft
        tracks = timeline.tracks.model_copy(update={"text": changed})
        return draft.model_copy(update={"timeline": timeline.model_copy(update={"tracks": tracks})})

    def _clear_of_source_text(
        self,
        draft: TimelineDraft,
        assets: RenderAssets,
        durations: Sequence[int],
        warnings: list[str],
    ) -> TimelineDraft:
        """`draft` with each text that has no placement moved to a default position (top, middle,
        bottom) where it does not cover the text already burned into the clip under it
        (`assets.source_text`); a text that cannot get clear stays, and so does a placed one (the
        person put it there): both are warned (`text_over_source_text`). Only full-frame clips
        count (panels show them smaller). No box under a text = that text is left as it is."""
        timeline = draft.timeline
        overlays = timeline.tracks.text
        if not overlays or assets.font is None:
            return draft
        spans = clip_spans(durations)
        per_clip = [
            () if clip.panels else assets.source_text.get(clip.scene_id, ())
            for clip in timeline.tracks.video
        ]
        layouter = self.layouter_for(assets.font)
        pack = timeline.font_pack or DEFAULT_FONT_PACK
        changed = list(overlays)
        for index, overlay in enumerate(overlays):
            blocked = boxes_in_window(spans, per_clip, overlay.start_ms, overlay.end_ms)
            if not blocked:
                continue

            def bounds_at(position: str | None, overlay: TextOverlay = overlay) -> SourceBox | None:
                moved = overlay.model_copy(update={"position": position})
                box = text_box(moved, pack, True, layouter)
                return box.bounds if box.fits else None

            position: str | None = overlay.position
            if overlay.placement is not None:
                here = bounds_at(position)
                clear = here is None or not overlaps(here, blocked)
            else:
                position, clear = free_position(overlay.position, bounds_at, blocked)
            if position != overlay.position:
                changed[index] = overlay.model_copy(update={"position": position})
                logger.info(
                    "overlay %s moves to %s: it covered the text of the clip", index, position
                )
            if not clear:
                message = (
                    f"text_over_source_text: overlay {index} covers the text that is already in "
                    "the clip"
                )
                logger.warning(message)
                warnings.append(message)
        if changed == list(overlays):
            return draft
        tracks = timeline.tracks.model_copy(update={"text": changed})
        return draft.model_copy(update={"timeline": timeline.model_copy(update={"tracks": tracks})})

    def _separate_texts(
        self,
        draft: TimelineDraft,
        assets: RenderAssets,
        durations: Sequence[int],
        warnings: list[str],
    ) -> TimelineDraft:
        """`draft` with each text that meets another one shown at the same time moved to a free
        spot (`text_collide.separate_texts`: it keeps off the text burned into the clip under it
        and, where a spot allows, off the dish); a pair that cannot be parted stays and is warned
        (`text_overlap`)."""
        timeline = draft.timeline
        overlays = timeline.tracks.text
        if len(overlays) < 2 or assets.font is None:
            return draft
        clips = timeline.tracks.video
        spans = clip_spans(durations)
        per_clip = [
            () if clip.panels else assets.source_text.get(clip.scene_id, ()) for clip in clips
        ]
        dishes: list[tuple[SourceBox, ...]] = []
        for clip in clips:
            point = assets.dish_focus.get(clip.scene_id)
            if point is None and clip.focus is not None:
                point = (clip.focus.x, clip.focus.y)
            alone = clip.layout == "single" and not clip.panels
            dishes.append((dish_box(*point),) if alone and point is not None else ())

        def avoid(index: int) -> Avoid:
            start, end = overlays[index].start_ms, overlays[index].end_ms
            return Avoid(
                hard=boxes_in_window(spans, per_clip, start, end),
                soft=boxes_in_window(spans, dishes, start, end),
            )

        pack = timeline.font_pack or DEFAULT_FONT_PACK
        found = separate_texts(
            timeline,
            pack,
            True,
            self.layouter_for(assets.font),
            body_ms=sum(durations),
            avoid=avoid,
        )
        for first, second in found.left:
            message = (
                f"text_overlap: overlay {first} and overlay {second} are drawn over each other "
                "and there is no free place to move one to"
            )
            logger.warning(message)
            warnings.append(message)
        if not found.moves:
            return draft
        changed = list(overlays)
        for index, move in found.moves.items():
            changed[index] = changed[index].model_copy(update=move)
            logger.info("overlay %s moves: it was drawn over another text (%s)", index, move)
        tracks = timeline.tracks.model_copy(update={"text": changed})
        return draft.model_copy(update={"timeline": timeline.model_copy(update={"tracks": tracks})})

    def _text(
        self,
        draft: TimelineDraft,
        assets: RenderAssets,
        profile: RenderProfile,
        expected: int,
        warnings: list[str],
    ) -> tuple[
        tuple[TextLayout, ...], tuple[StagedFile, ...], list[str | _LookLayer | _TurnedText]
    ]:
        """The layout of every overlay, the files the text needs and, in overlay order, its
        drawtext filters, its look layers (`_LookLayer`, only with `render_text_looks`) and its
        turned plain overlays (`_TurnedText`, a placement with a rotation)."""
        overlays = draft.timeline.tracks.text
        if not overlays:
            return (), (), []
        font = assets.font
        if font is None:
            raise FilterGraphError("no font with Vietnamese support was found for on-screen text")
        layouter = self.layouter_for(font)
        scale = profile.scale
        layouts: list[TextLayout] = []
        staged: list[StagedFile] = [StagedFile(FONT_NAME, copy_from=font)]
        filters: list[str | _LookLayer | _TurnedText] = []
        looks = self.settings.render_text_looks
        pack = draft.timeline.font_pack or DEFAULT_FONT_PACK
        limit = self.settings.render_expensive_looks
        capped = capped_overlays(overlays, pack, limit) if looks else frozenset()
        unverified = frozenset(unverified_labels(draft.timeline)) if looks else frozenset()
        for index, overlay in enumerate(overlays):
            if looks and overlay.look is not None:
                looked = look_text(overlay, pack)
                if isinstance(looked, LookText):
                    layouts.append(looked.layout)
                    if index in unverified:  # a label that names no dish the clip has verified
                        message = (
                            f"label_look_skipped: overlay {index} is not drawn: a label look "
                            f"({overlay.look}) needs a dish that the timeline verified for the clip"
                        )
                        logger.warning(message)
                        warnings.append(message)
                        continue
                    motion: str | None
                    wipe: Wipe | None = None
                    shine: Shine | None = None
                    pieces: tuple[LookPiece, ...] = ()
                    if overlay.look in OWN_MOTION and overlay.animation not in GENERIC_CHOICES:
                        motion, wipe, shine, pieces = self._own_motion(
                            index,
                            overlay.look,
                            looked,
                            index in capped,
                            expensive_limit(overlays, limit),
                            warnings,
                        )
                    else:
                        motion = LOOK_MOTIONS.get(overlay.animation)
                        if motion is None:
                            message = (
                                f"text_animation_simplified: overlay {index} is drawn as a text "
                                f"look; {overlay.animation} is drawn as fade"
                            )
                            logger.warning(message)
                            warnings.append(message)
                            motion = "fade"
                    for file in [
                        StagedFile(piece.file_name, data=piece.png) for piece in pieces
                    ] or [StagedFile(looked.file_name, data=looked.picture.png)]:
                        if not any(item.name == file.name for item in staged):
                            staged.append(file)
                    filters.append(
                        _LookLayer(
                            index,
                            looked,
                            motion,
                            min(overlay.start_ms, expected),
                            min(overlay.end_ms, expected),
                            wipe,
                            shine,
                            pieces,
                        )
                    )
                    continue
                message = f"text_look_skipped: overlay {index} is drawn as plain text: {looked}"
                logger.warning(message)
                warnings.append(message)
            animation = overlay.animation
            punched = self._punch_layout(index, overlay, layouter) if animation == "punch" else None
            if animation == "punch" and punched is None:
                animation = "pop"  # not a hook at 0 ms, or no room: the plain pop
            layout = (
                punched[0]
                if punched is not None
                else layouter.layout(
                    overlay.text, overlay.style, overlay.position, overlay.placement
                )
            )
            if not layout.fits:
                raise FilterGraphError(
                    f"text overlay {index} does not fit the safe zone: {'; '.join(layout.problems)}"
                )
            layouts.append(layout)
            if overlay.style in READABLE_STYLES and layout.font_size < MIN_READABLE_SIZE:
                message = f"text_small: overlay {index} is drawn at {layout.font_size} px"
                logger.warning(message)
                warnings.append(message)
            start = min(overlay.start_ms, expected)
            end = min(overlay.end_ms, expected)
            if layout.rotation != 0:  # the layer path: drawn, turned, overlaid as one picture
                if animation not in TURNED_MOTIONS:
                    message = (
                        f"text_animation_simplified: overlay {index} is turned "
                        f"{layout.rotation:g} degrees; {animation} is drawn as fade"
                    )
                    logger.warning(message)
                    warnings.append(message)
                    animation = "fade"
                name = f"overlay_{index:02d}.txt"
                staged.append(StagedFile(name, text=layout.file_text))
                filters.append(_TurnedText(index, name, layout, animation, start, end))
                continue
            if animation in TWO_LAYER_ANIMATIONS:
                words = len(word_boxes(layout, layouter.measure))
                if words > TWO_LAYER_MAX_WORDS:
                    message = (
                        f"text_animation_simplified: overlay {index} has {words} words; "
                        f"{animation} suits at most {TWO_LAYER_MAX_WORDS}, so it is drawn as fade"
                    )
                    logger.warning(message)
                    warnings.append(message)
                    animation = "fade"
            if animation in WORD_ANIMATIONS:
                files, drawn = self._animated_words(
                    index, animation, layout, layouter, scale, start, end, self.settings.render_fps
                )
                staged += files
                filters += drawn
                continue
            if animation in ("typewriter", "highlight"):
                files, drawn = self._word_text(
                    index, overlay, layout, layouter, scale, start, end, warnings
                )
                staged += files
                filters += drawn
                continue
            if animation == "marker":
                files, drawn = self._marker_words(
                    index, overlay, layout, layouter, scale, start, end, warnings
                )
                staged += files
                filters += drawn
                continue
            if animation == "slam":
                files, drawn = self._slam_words(index, layout, layouter, scale, start, end)
                staged += files
                filters += drawn
                continue
            name = f"overlay_{index:02d}.txt"
            staged.append(StagedFile(name, text=layout.file_text))
            padding = max(1, round(BOX_PADDING * scale))
            if punched is not None:
                filters.append(
                    self._punch_text(name, layout, punched[1], scale, start, end, padding)
                )
                continue
            if layout.anchor == "bottom":
                bottom = round((layout.top + layout.height) * scale)
                y = f"{bottom - padding}-text_h"
            elif layout.anchor == "center":
                middle = round((layout.top + layout.height / 2) * scale)
                y = f"{middle}-text_h/2"
            else:
                y = str(round((layout.top + BOX_PADDING) * scale))
            size = max(8, round(layout.font_size * scale))
            fontsize, alpha = str(size), ""
            if animation == "pop":
                ramp = f"clip((t-{_seconds(start)})/{_seconds(POP_MS)},0,1)"
                fontsize = f"'max(8,round({size}*({POP_FROM:g}+{1 - POP_FROM:g}*{ramp})))'"
                alpha = f"alpha='{ramp}':"
            elif animation == "fade":
                fade = _seconds(FADE_MS)
                alpha = (
                    f"alpha='clip(min((t-{_seconds(start)})/{fade},"
                    f"({_seconds(end)}-t)/{fade}),0,1)':"
                )
            x = (  # a placement moves the block sideways: centred on its own x
                "(w-text_w)/2"
                if layout.center_x == REF_WIDTH / 2
                else f"{round(layout.center_x * scale)}-text_w/2"
            )
            filters.append(
                f"drawtext=fontfile={FONT_NAME}:textfile={name}:expansion=none:"
                f"fontsize={fontsize}:fontcolor=white:"
                f"borderw={max(1, round(3 * scale))}:bordercolor=black@0.85:"
                f"box=1:boxcolor=black@0.4:boxborderw={padding}:text_align=center:"
                f"x={x}:y={y}:{alpha}"
                f"enable='between(t,{_seconds(start)},{_seconds(end)})'"
            )
        return tuple(layouts), tuple(staged), filters

    @staticmethod
    def _own_motion(
        index: int,
        look: str,
        looked: LookText,
        capped: bool,
        limit: int,
        warnings: list[str],
    ) -> tuple[str, Wipe | None, Shine | None, tuple[LookPiece, ...]]:
        """The motion of a look that has one of its own (`look_motion.OWN_MOTION`): (the motion's
        name, its wipe, its shine, its pieces). Over the cost cap, or when its pieces cannot be
        drawn (a turned picture, too many letters), it is a fade (warning)."""
        if capped:
            message = (
                f"look_cost_capped: overlay {index} (look {look}) is drawn with a fade: a video "
                f"keeps at most {limit} of the looks that cost render time"
            )
            logger.warning(message)
            warnings.append(message)
            return "fade", None, None, ()
        own = OWN_MOTION[look]
        if own != "pieces":
            return own, WIPES.get(look), SHINES.get(look), ()
        pieces = look_pieces(looked.request) if looked.rotation == 0 else ()
        if not pieces or len(pieces) > MAX_PIECES:
            why = "it is turned" if looked.rotation != 0 else "it has too many parts"
            message = (
                f"text_animation_simplified: overlay {index} (look {look}) cannot move part by "
                f"part ({why}); it is drawn as fade"
            )
            logger.warning(message)
            warnings.append(message)
            return "fade", None, None, ()
        return "pieces", None, None, pieces

    @staticmethod
    def _look_chains(
        parts: Sequence[str | _LookLayer | _TurnedText],
        inputs: Mapping[int, int],
        profile: RenderProfile,
        fps: int,
        head: str,
        piece_inputs: Mapping[int, Sequence[int]] | None = None,
    ) -> tuple[list[str], str, str]:
        """The text drawn in overlay order on `head`: each run of drawtext filters closes into a
        label, each look is its picture overlaid on top (`[lk<i>]`, `[vlk<i>]`), each turned
        plain overlay its turned layer (`[tt<i>]`, `[vtt<i>]`). Returns the chains, the last
        label and the drawtext filters left for the final chain.

        A picture (one PNG frame, `IMAGE_INPUT_ARGS`) is looped for its time on screen (like the
        sticker), scaled once to the render size (the PNG is drawn for the 1080x1920 frame),
        moved (pop: scaled per frame, `eval=frame`; fade/up: `fade` on its alpha), shifted to its
        start and overlaid centred on its box (`overlay_w/h`, so a popping picture grows about
        its centre; up: `y` eases LOOK_UP_PX down to 0). `eof_action=pass`: gone at its end. A
        turn is already in the picture (`turned_look_png`). A look with no time on screen (past
        the script's end) has no input and draws nothing.

        A turned plain overlay is a `color` canvas the size of its block, filled with the block's
        40 % box, its lines drawn on it (centred, as drawtext centres them), turned by `rotate` on
        a transparent canvas just big enough (`_turned_size`), then moved like a picture (none,
        fade, pop) and overlaid centred on the block's centre."""
        scale = profile.scale
        chains: list[str] = []
        pending: list[str] = []
        for part in parts:
            if isinstance(part, str):
                pending.append(part)
                continue
            number = part.index
            turned = isinstance(part, _TurnedText)
            if (turned and part.end_ms <= part.start_ms) or (not turned and number not in inputs):
                continue
            if pending:
                chains.append(f"[{head}]{','.join(pending)}[vtx{number}]")
                head, pending = f"vtx{number}", []
            life = part.end_ms - part.start_ms
            if isinstance(part, _LookLayer) and (
                part.pieces or part.wipe or part.shine or part.motion in OWN_BASE_MOTIONS
            ):  # a look's own motion (look_motion): wipe, shine, stamp, split, pieces ...
                picture = part.look.picture
                centre = (part.look.centre_x, part.look.centre_y)
                if part.pieces:
                    own, head = piece_chains(
                        number=number,
                        sources=(piece_inputs or {})[number],
                        pieces=part.pieces,
                        look=part.look.request.look,
                        union=(picture.width, picture.height),
                        centre=centre,
                        scale=scale,
                        fps=fps,
                        head=head,
                        life_ms=life,
                        start_ms=part.start_ms,
                    )
                else:
                    own, head = layer_chains(
                        number=number,
                        source=inputs[number],
                        ref=(picture.width, picture.height),
                        centre=centre,
                        scale=scale,
                        fps=fps,
                        head=head,
                        life_ms=life,
                        start_ms=part.start_ms,
                        motion=part.motion,
                        wipe=part.wipe,
                        shine=part.shine,
                    )
                chains += own
                continue
            if isinstance(part, _TurnedText):
                block = part.layout
                padding = max(1, round(BOX_PADDING * scale))
                font_px = max(8, round(block.font_size * scale))
                canvas_w = max(2, round(block.width * scale) + 2 * padding)
                canvas_h = max(
                    2,
                    round(block.height * scale),
                    round(len(block.lines) * TURNED_LINE_ROOM * font_px) + 2 * padding,
                )
                width, height = _turned_size(canvas_w, canvas_h, block.rotation)
                radians = f"{math.radians(block.rotation):.6f}"
                text = (
                    f"drawtext=fontfile={FONT_NAME}:textfile={part.file_name}:expansion=none:"
                    f"fontsize={font_px}:text_align=center:x=(w-text_w)/2:y=(h-text_h)/2"
                )
                # drawtext's own box hugs the text (padding all round, centred on the canvas),
                # drawn first as an opaque box under an invisible text, then taken to 40 % (a box
                # drawn at 40 % straight onto a transparent canvas would come out at 16 %); the
                # lines go on top of it.
                steps = [
                    f"color=c=black@0:s={canvas_w}x{canvas_h}:r={fps}:d={_seconds(life)},"
                    f"format=rgba,{text}:fontcolor=black@0:box=1:boxcolor=black@1:"
                    f"boxborderw={padding},colorchannelmixer=aa=0.4,"
                    f"{text}:fontcolor=white:borderw={max(1, round(3 * scale))}:"
                    f"bordercolor={TURNED_BORDER_COLOR}",
                    f"rotate=a={radians}:ow={width}:oh={height}:c=black@0",
                ]
                label, out = f"tt{number}", f"vtt{number}"
                centre_x, centre_y = block.center_x, block.top + block.height / 2
            else:
                picture = part.look.picture
                width = max(2, round(picture.width * scale))
                height = max(2, round(picture.height * scale))
                steps = [
                    f"[{inputs[number]}:v:0]format=rgba,"
                    f"loop=loop={math.ceil(life / 1000 * 50) + 5}:"
                    f"size=1,trim=duration={_seconds(life)},fps={fps},setpts=PTS-STARTPTS"
                ]
                if part.motion != "pop" and (width, height) != (picture.width, picture.height):
                    steps.append(f"scale={width}:{height}:flags=lanczos")
                label, out = f"lk{number}", f"vlk{number}"
                centre_x, centre_y = part.look.centre_x, part.look.centre_y
            if part.motion == "pop":
                p = f"clip(t/{_seconds(POP_MS)},0,1)"
                k = f"({_num(POP_FROM)}+{_num(1 - POP_FROM)}*(1-pow(1-{p},3)))"
                steps.append(
                    f"scale=w='max(2,round({width}*{k}))':h='max(2,round({height}*{k}))':"
                    f"eval=frame:flags=lanczos"
                )
            fade = min(POP_MS if part.motion == "pop" else FADE_MS, life // 2)
            if part.motion != "none" and fade > 0:
                steps.append(f"fade=t=in:st=0:d={_seconds(fade)}:alpha=1")
                if part.motion == "fade":
                    steps.append(
                        f"fade=t=out:st={_seconds(life - fade)}:d={_seconds(fade)}:alpha=1"
                    )
            steps.append(f"setpts=PTS+{_seconds(part.start_ms)}/TB[{label}]")
            chains.append(",".join(steps))
            y = f"{_num(centre_y * scale)}-overlay_h/2"
            if part.motion == "up":
                y += (
                    f"+{_num(LOOK_UP_PX * scale)}*"
                    f"pow(1-clip((t-{_seconds(part.start_ms)})/{_seconds(LOOK_UP_MS)},0,1),3)"
                )
            chains.append(
                f"[{head}][{label}]overlay=x='{_num(centre_x * scale)}-overlay_w/2':"
                f"y='{y}':eof_action=pass:format=auto,format=yuv420p[{out}]"
            )
            head = out
        return chains, head, ",".join(pending) + "," if pending else ""

    @staticmethod
    def _punch_layout(
        index: int, overlay: TextOverlay, layouter: TextLayouter
    ) -> tuple[TextLayout, float] | None:
        """The narrow layout and the peak scale of a punched hook, or None when it is drawn as
        `pop` instead (not the hook at 0 ms, more lines than the style allows in the narrow
        wrap, or a peak under HOOK_PUNCH_MIN). Never an error."""
        if not _is_hook_punch(overlay):
            return None
        narrow = TextLayouter(layouter.measure, hook_punch_zone(layouter.zone)).layout(
            overlay.text, overlay.style, overlay.position
        )
        if not narrow.fits:
            logger.info("punch of overlay %s: no room in the narrow wrap; drawn as pop", index)
            return None
        peak = punch_peak(narrow, layouter.zone, BOX_PADDING, HOOK_PUNCH_FROM)
        if peak < HOOK_PUNCH_MIN:
            logger.info("punch of overlay %s: peak %.2f is too small; drawn as pop", index, peak)
            return None
        return narrow, peak

    @staticmethod
    def _punch_text(
        name: str,
        layout: TextLayout,
        peak: float,
        scale: float,
        start: int,
        end: int,
        padding: int,
    ) -> str:
        """One drawtext like `pop`'s (box, centred, border) whose size is SZ*K and whose top is
        rest - (K-1)*H/2 (the block grows about its centre), K = 1 + (peak-1)*exp(-6.931*p) for
        p = 0 -> 1 over HOOK_PUNCH_MS (expo-out, exactly 1 from then on), less a
        HOOK_PUNCH_SETTLE dip over the next HOOK_PUNCH_SETTLE_MS. At rest K is exactly 1 and the
        top is exactly where the normal top-anchored layout puts it."""
        size = max(8, round(layout.font_size * scale))
        gain = math.floor((peak - 1) * 1000) / 1000  # never rounds up past the room
        ramp = f"clip((t-{_seconds(start)})/{_seconds(HOOK_PUNCH_MS)},0,1)"
        settle = f"clip((t-{_seconds(start + HOOK_PUNCH_MS)})/{_seconds(HOOK_PUNCH_SETTLE_MS)},0,1)"
        k = (
            f"(1+{_num(gain)}*exp(-6.931*{ramp})*lt({ramp},1)"
            f"-{HOOK_PUNCH_SETTLE:g}*sin(PI*{settle}))"
        )
        height = len(layout.lines) * round(layout.font_size * LINE_HEIGHT) * scale
        rest = round((layout.top + BOX_PADDING) * scale)
        return (
            f"drawtext=fontfile={FONT_NAME}:textfile={name}:expansion=none:"
            f"fontsize='max(8,round({size}*{k}))':fontcolor=white:"
            f"borderw={max(1, round(3 * scale))}:bordercolor=black@0.85:"
            f"box=1:boxcolor=black@0.4:boxborderw={padding}:text_align=center:"
            f"x=(w-text_w)/2:y='{rest}-({k}-1)*{_num(height)}/2':"
            f"enable='between(t,{_seconds(start)},{_seconds(end)})'"
        )

    @staticmethod
    def _word_text(
        index: int,
        overlay: TextOverlay,
        layout: TextLayout,
        layouter: TextLayouter,
        scale: float,
        start: int,
        end: int,
        warnings: list[str],
    ) -> tuple[list[StagedFile], list[str]]:
        """Typewriter and highlight: one drawtext per word at its measured place (one baseline
        per line with `y_align=font`) over one box for the block. Typewriter shows the words
        one after another within min(1 s, half the overlay); highlight colours the phrase (a
        phrase not found in the drawn text leaves the words plain, with a warning)."""
        boxes = word_boxes(layout, layouter.measure)
        marked: frozenset[int] = frozenset()
        if overlay.animation == "highlight":
            marked = highlighted_words(layout, boxes, overlay.highlight_text)
            if not marked:
                message = (
                    f"highlight of overlay {index}: the phrase {overlay.highlight_text!r} is "
                    "not in the drawn text; the words are drawn plain"
                )
                logger.warning(message)
                warnings.append(message)
        reveal = (
            min(TYPEWRITER_MAX_MS, (end - start) // 2) if overlay.animation == "typewriter" else 0
        )
        appears = [start + reveal * number // len(boxes) for number in range(len(boxes))]
        filters = _reveal_box(layout, boxes, layouter.measure, appears, scale, end)
        files: list[StagedFile] = []
        size = max(8, round(layout.font_size * scale))
        for number, box in enumerate(boxes):
            name = f"overlay_{index:02d}_w{number:02d}.txt"
            files.append(StagedFile(name, text=box.text))
            appear = appears[number]
            colour = ACCENT_COLOR if number in marked else "white"
            filters.append(
                _word_draw(
                    name,
                    size,
                    colour,
                    str(round(box.x * scale)),
                    str(round(box.y * scale)),
                    appear,
                    end,
                    border=max(1, round(3 * scale)),
                )
            )
        return files, filters

    @staticmethod
    def _marker_words(
        index: int,
        overlay: TextOverlay,
        layout: TextLayout,
        layouter: TextLayouter,
        scale: float,
        start: int,
        end: int,
        warnings: list[str],
    ) -> tuple[list[StagedFile], list[str]]:
        """marker: the block's fixed box, then for each run of the phrase's words on one line an
        accent-coloured block that wipes in over MARKER_MS in MARKER_STEPS stepped `drawbox`es
        (each later one covers the one before), then one drawtext per word: unmarked words white
        from the start; marked words white (with border) until the wipe is done, then MARKER_INK
        without a border. The rectangle is the run's words +-MARKER_PAD px wide and one line
        high, so it lies inside the block. A phrase that is missing or not in the drawn text
        leaves every word plain (white, a warning)."""
        boxes = word_boxes(layout, layouter.measure)
        marked = highlighted_words(layout, boxes, overlay.highlight_text)
        if not marked:
            message = (
                f"marker of overlay {index}: the phrase {overlay.highlight_text!r} is "
                "not in the drawn text; the words are drawn plain"
            )
            logger.warning(message)
            warnings.append(message)
        span = end - start
        wipe_on = start + min(MARKER_DELAY_MS, span // 4)
        wipe = min(MARKER_MS, span // 4)
        filters = [_block_box(layout, scale, start, end)]
        runs: list[list[int]] = []
        for number in sorted(marked):
            if runs and runs[-1][-1] == number - 1 and boxes[number].line == boxes[number - 1].line:
                runs[-1].append(number)
            else:
                runs.append([number])
        height = round(layout.font_size * LINE_HEIGHT)
        for run in runs:
            first, last = boxes[run[0]], boxes[run[-1]]
            width = (
                last.x
                + layouter.measure.width(last.text, layout.font_size)
                - first.x
                + 2 * MARKER_PAD
            )
            left, top = round((first.x - MARKER_PAD) * scale), round(first.y * scale)
            full = round(width * scale)
            for step in range(MARKER_STEPS):
                filters.append(
                    f"drawbox=x={left}:y={top}:w={round(full * (step + 1) / MARKER_STEPS)}:"
                    f"h={round(height * scale)}:color={ACCENT_COLOR}:t=fill:"
                    f"enable='between(t,{_seconds(wipe_on + wipe * step // MARKER_STEPS)},"
                    f"{_seconds(end)})'"
                )
        size = max(8, round(layout.font_size * scale))
        border = max(1, round(3 * scale))
        files: list[StagedFile] = []
        done = wipe_on + wipe
        for number, box in enumerate(boxes):
            name = f"overlay_{index:02d}_w{number:02d}.txt"
            files.append(StagedFile(name, text=box.text))
            x, y = str(round(box.x * scale)), str(round(box.y * scale))
            if number not in marked:
                filters.append(_word_draw(name, size, "white", x, y, start, end, border=border))
                continue
            filters.append(_word_draw(name, size, "white", x, y, start, done, border=border))
            filters.append(_word_draw(name, size, MARKER_INK, x, y, done, end, border=0))
        return files, filters

    @staticmethod
    def _slam_words(
        index: int,
        layout: TextLayout,
        layouter: TextLayouter,
        scale: float,
        start: int,
        end: int,
    ) -> tuple[list[StagedFile], list[str]]:
        """slam: one drawtext per word (its text in its own staged file) over one fixed box for
        the block. The words enter in chunks of 2-3 (`slam_chunks`), one chunk after another
        within min(SLAM_REVEAL_MAX_MS, half the overlay). A chunk starts at K = `slam_peak` times
        its size and settles to exactly 1 in SLAM_MS (ease-out-back: it dips to about 97 % of
        the way, never above the peak): `fontsize` is SZ*K and each word's place is
        centre + (rest - centre)*K, so the chunk grows about its own centre, uses no text
        size, and at K = 1 the word is exactly where `word_boxes` puts it."""
        boxes = word_boxes(layout, layouter.measure)
        sizes = slam_chunks(len(boxes))
        reveal = min(SLAM_REVEAL_MAX_MS, (end - start) // 2)
        size = max(8, round(layout.font_size * scale))
        border = max(1, round(3 * scale))
        line = round(layout.font_size * LINE_HEIGHT)
        onsets = [
            start + reveal * number // len(sizes)
            for number, count in enumerate(sizes)
            for _ in range(count)
        ]
        swell: list[float] = []  # the factor each word starts at: its box swells with it
        place = 0
        for count in sizes:
            chunk = boxes[place : place + count]
            span_box = (
                min(box.x for box in chunk),
                chunk[0].y,
                max(box.x + layouter.measure.width(box.text, layout.font_size) for box in chunk),
                chunk[-1].y + line,
            )
            peak = slam_peak(span_box, layout, layouter.zone, SLAM_FROM)
            swell += [1 + math.floor((peak - 1) * 1000) / 1000] * count
            place += count
        filters = _reveal_box(layout, boxes, layouter.measure, onsets, scale, end, swell)
        files: list[StagedFile] = []
        first = 0
        for number, count in enumerate(sizes):
            chunk = boxes[first : first + count]
            onset = start + reveal * number // len(sizes)
            left = min(box.x for box in chunk)
            right = max(box.x + layouter.measure.width(box.text, layout.font_size) for box in chunk)
            top, bottom = chunk[0].y, chunk[-1].y + line
            peak = slam_peak((left, top, right, bottom), layout, layouter.zone, SLAM_FROM)
            gain = math.floor((peak - 1) * 1000) / 1000  # never rounds up past the room
            q = f"(clip((t-{_seconds(onset)})/{_seconds(SLAM_MS)},0,1)-1)"
            k = f"(1-{_num(gain)}*{q}*{q}*({_num(SLAM_BACK + 1)}*{q}+{_num(SLAM_BACK)}))"
            cx, cy = round((left + right) / 2 * scale), round((top + bottom) / 2 * scale)
            for box in chunk:
                name = f"overlay_{index:02d}_w{first + chunk.index(box):02d}.txt"
                files.append(StagedFile(name, text=box.text))
                x0, y0 = round(box.x * scale), round(box.y * scale)
                filters.append(
                    _word_draw(
                        name,
                        f"'max(8,round({size}*{k}))'",
                        "white",
                        f"'{cx}+({x0}-{cx})*{k}'",
                        f"'{cy}+({y0}-{cy})*{k}'",
                        onset,
                        end,
                        border=border,
                    )
                )
            first += count
        return files, filters

    @staticmethod
    def _animated_words(
        index: int,
        animation: str,
        layout: TextLayout,
        layouter: TextLayouter,
        scale: float,
        start: int,
        end: int,
        fps: int = 30,
    ) -> tuple[list[StagedFile], list[str]]:
        """wave, bounce, slide_in, shake_text, color_shift, karaoke: one drawtext per word (two
        for the last two) at the word's measured place (`word_boxes`, one baseline per line with
        `y_align=font`) over one fixed box for the block. `x`, `y` and `alpha` are expressions of
        `t` (separate from the text, which stays in its staged file with `expansion=none`).
        Every motion stays within the block's own padding plus TEXT_REACH px, never leaves the
        safe zone, and every word ends at the exact place `word_boxes` gives it."""
        boxes = word_boxes(layout, layouter.measure)
        count = len(boxes)
        size = max(8, round(layout.font_size * scale))
        border = max(1, round(3 * scale))
        span = end - start
        seconds = _seconds(start)
        if animation in ("bounce", "slide_in"):  # the words come one after another: so does the box
            step, motion, fade_ms = (
                (BOUNCE_STEP_MS, BOUNCE_MS, BOUNCE_ALPHA_MS)
                if animation == "bounce"
                else (SLIDE_STEP_MS, SLIDE_MS, SLIDE_MS)
            )
            gap = _stagger(count, step, motion, span)
            filters = _flow_box(
                layout,
                boxes,
                layouter.measure,
                [start + n * gap for n in range(count)],
                scale,
                end,
                ramp_ms=fade_ms,
                power=2 if animation == "bounce" else 3,
                fps=fps,
            )
        else:
            filters = [_block_box(layout, scale, start, end)]
        names = [f"overlay_{index:02d}_w{n:02d}.txt" for n in range(count)]
        files = [StagedFile(name, text=box.text) for name, box in zip(names, boxes, strict=True)]

        def draw(
            n: int,
            x: str,
            y: str,
            on: int,
            off: int,
            *,
            accent: bool = False,
            alpha: str = "",
            edge: int = border,
        ) -> None:
            colour = ACCENT_COLOR if accent else "white"
            filters.append(
                _word_draw(names[n], size, colour, x, y, on, off, border=edge, alpha=alpha)
            )

        # room above the first line a fall may use: its padding, plus up to TEXT_REACH while the
        # block is that far below the safe zone's top edge
        up = BOX_PADDING + min(TEXT_REACH, max(0, layout.top - layouter.zone.top))
        for n, box in enumerate(boxes):
            x0, y0 = round(box.x * scale), round(box.y * scale)
            if animation == "wave":
                ramp = f"clip((t-{seconds})/{_seconds(WAVE_RAMP_MS)},0,1)"
                y = (
                    f"'{y0}+{_num(WAVE_AMPLITUDE * scale)}*{ramp}*"
                    f"sin(2*PI*(t-{seconds})/{WAVE_PERIOD_S:g}-{_num(n * WAVE_PHASE)})'"
                )
                draw(n, str(x0), y, start, end)
            elif animation == "bounce":
                on = start + n * _stagger(count, BOUNCE_STEP_MS, BOUNCE_MS, span)
                tau = f"clip((t-{_seconds(on)})/{_seconds(BOUNCE_MS)},0,1)"
                drop = _num(min(BOUNCE_DROP, up) * scale)
                y = f"'{y0}-{drop}*exp(-3.5*{tau})*cos(7.854*{tau})*lt({tau},1)'"
                alpha = f"alpha='clip((t-{_seconds(on)})/{_seconds(BOUNCE_ALPHA_MS)},0,1)':"
                draw(n, str(x0), y, on, end, alpha=alpha)
            elif animation == "slide_in":
                on = start + n * _stagger(count, SLIDE_STEP_MS, SLIDE_MS, span)
                tau = f"clip((t-{_seconds(on)})/{_seconds(SLIDE_MS)},0,1)"
                left = round((layout.left - TEXT_REACH) * scale)
                reach = _num(x0 - max(x0 - SLIDE_FROM * scale, left))
                x = f"'{x0}-{reach}*pow(1-{tau},3)'"
                draw(n, x, str(y0), on, end, alpha=f"alpha='{tau}':")
            elif animation == "shake_text":
                decay = f"(1-clip((t-{seconds})/{_seconds(SHAKE_TEXT_MS)},0,1))"
                x = f"'{x0}+{_num(SHAKE_TEXT_X * scale)}*{decay}*sin(2*PI*13*(t-{seconds}))'"
                y = f"'{y0}+{_num(SHAKE_TEXT_Y * scale)}*{decay}*sin(2*PI*17*(t-{seconds})+1)'"
                draw(n, x, y, start, end)
            elif animation == "color_shift":
                mix = f"0.5-0.5*cos(2*PI*(t-{seconds})/{COLOR_SHIFT_PERIOD_S:g})"
                draw(n, str(x0), str(y0), start, end)
                # the accent layer has no border (the white one's stays) and fades in over it
                draw(n, str(x0), str(y0), start, end, accent=True, alpha=f"alpha='{mix}':", edge=0)
            else:  # karaoke: white until the word's turn, accent from then on
                turn = start + span * (n + 1) // (count + 1)
                draw(n, str(x0), str(y0), start, turn)
                draw(n, str(x0), str(y0), turn, end, accent=True)
        return files, filters

    # ------------------------------------------------------------------ audio
    @staticmethod
    def _audio_mix(
        assets: RenderAssets,
        expected: int,
        total: str,
        voice_index: int,
        music_index: int,
        ducking: bool,
        *,
        keep_source: bool = True,
        voice_start_ms: int,
        pad_bed: bool = False,
    ) -> list[str]:
        fmt = "aformat=sample_fmts=fltp:channel_layouts=stereo"
        chains: list[str] = []
        if keep_source:
            pad = f",apad=whole_dur={total}" if pad_bed else ""  # source sound ends with the script
            chains.append(
                f"[ajoin]loudnorm=I={SOURCE_LUFS}:TP=-1.5:LRA=11,aresample={AUDIO_RATE},{fmt}{pad}[bed]"
            )
        mix: list[str] = []
        sidechains = 0
        if assets.voiceover is not None:
            ducked_bed = ducking and keep_source
            ducked_music = ducking and assets.music is not None
            sidechains = int(ducked_bed) + int(ducked_music)
            start = voice_start_ms
            outputs = ["vo_mix"] + [f"vo_sc{i}" for i in range(sidechains)]
            labels = "".join(f"[{name}]" for name in outputs)
            chains.append(
                f"[{voice_index}:a:0]aresample={AUDIO_RATE},{fmt},"
                f"adelay={start}|{start},"
                f"loudnorm=I={VOICE_LUFS}:TP=-1.5:LRA=7,aresample={AUDIO_RATE},{fmt},"
                f"apad=whole_dur={total},atrim=duration={total},asetpts=PTS-STARTPTS"
                + (f",asplit={len(outputs)}{labels}" if len(outputs) > 1 else "[vo_mix]")
            )
            mix.append("vo_mix")
        sc_next = 0
        if keep_source and ducking:
            chains.append(
                f"[bed][vo_sc{sc_next}]sidechaincompress=threshold=0.03:ratio=12:attack=15:"
                f"release=400:makeup=1[bed_d]"
            )
            sc_next += 1
        if keep_source:
            mix.insert(0, "bed_d" if ducking else "bed")
        if assets.music is not None:
            if keep_source:
                music_lufs = MUSIC_LUFS
            else:
                music_lufs = MUSIC_BED_LUFS if assets.voiceover is not None else MUSIC_ALONE_LUFS
            fade_out_at = max(0.0, expected / 1000 - 1.5)
            chains.append(
                f"[{music_index}:a:0]aresample={AUDIO_RATE},{fmt},atrim=duration={total},"
                f"asetpts=PTS-STARTPTS,loudnorm=I={music_lufs}:TP=-3:LRA=7,aresample={AUDIO_RATE},"
                f"{fmt},afade=t=in:st=0:d=1,afade=t=out:st={fade_out_at:.3f}:d=1.5[mus]"
            )
            music_label = "mus"
            if ducking and assets.voiceover is not None:
                chains.append(
                    f"[mus][vo_sc{sc_next}]sidechaincompress=threshold=0.03:ratio=12:attack=15:"
                    f"release=400:makeup=1[mus_d]"
                )
                music_label = "mus_d"
            mix.append(music_label)
        tail = (
            f"alimiter=limit={LIMITER}:level=0,aresample={AUDIO_RATE},{fmt},"
            f"apad=whole_dur={total},atrim=duration={total},asetpts=PTS-STARTPTS[aout]"
        )
        if not mix:  # muted, no music, no voice-over: an explicit silent track of the full length
            chains.append(
                f"anullsrc=r={AUDIO_RATE}:cl=stereo:d={total},aformat=sample_fmts=fltp:"
                f"channel_layouts=stereo,{tail}"
            )
        elif len(mix) == 1:
            chains.append(f"[{mix[0]}]{tail}")
        else:
            inputs = "".join(f"[{name}]" for name in mix)
            chains.append(
                f"{inputs}amix=inputs={len(mix)}:duration=first:normalize=0:dropout_transition=0,"
                f"{tail}"
            )
        return chains
