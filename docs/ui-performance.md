# UI rendering and interaction policy

- `motion.css` owns shared press, focus, loading and panel transitions. Theme artwork stays in `aero.css`; do not add another per-button press animation there. Prefer transform/opacity; avoid `transition: all`, permanent `will-change` and idle animation loops.
- Reduced motion disables CSS animation/transitions; page/orb/ripple JavaScript checks the same preference. Native dialog exit transitions progressively enhance browsers supporting discrete display/overlay transitions. Other browsers close immediately.
- `frame_queue.js` batches streamed chunks into one DOM write per animation frame. Cancel pending work before final/error rendering; recheck conversation identity inside the write callback. Chat scroll anchoring is immediate so stream updates and history prepend do not restart smooth-scroll animations.
- Search waits 180 ms after input, respects composition, aborts superseded requests and checks request identity before rendering. Navigation invalidates pending search work too.
- Glass rendering groups layout reads before canvas writes, skips unchanged geometry and hidden documents, and reuses its WebGL context across theme changes. A lost context removes the lens overlay, leaving CSS glass usable.
- Glass uses one shared WebGL renderer with snapshots at up to 2× density. Coarse pointers use it on the chat toolbar, composer and two short action sheets. Their scroll updates use scrollend only. Keep long lists and message bubbles out of the target set. Static wallpaper is sampled, never message contents.
- The service worker precaches a required public shell per release, then serves it cache-first. **Bump `CACHE` in `sw.js` for every static release**; classify each new static file in `ASSETS` or `optional` (the coverage test enforces this). Each optional asset is cached separately. Missing effects and photos must allow installation. A failed core installation must leave the previous worker active. Never cache API responses. Query parameters still reach client routing, but share the same cached HTML.
- Only server-confirmed appearance documents are cached in localStorage. Unsaved theme previews are not persisted; `no-css` recovery also applies to cached appearance. Theme requests still refresh the saved appearance from the server.
- `busyAction` owns disabled/aria-busy restoration and duplicate-click prevention for opted-in actions. Errors remain the caller's responsibility; do not suppress failures or put a global lock around unrelated controls.
- Mobile sidebar closure makes its controls inert. Opening keeps keyboard focus inside the drawer; closing returns focus to its trigger when appropriate.

Verification: Node regression tests cover stream batching/cancellation, late responses and busy actions. A read-only fixture preview was checked in desktop Chrome and a 393 × 852 viewport for sidebar, search, conversation navigation, dialog close and theme tabs. This is not iPhone/Safari hardware testing or an FPS benchmark.

## Chat water and control feedback

The Aero and Lagoon presets draw a pointer-transparent layer behind the chat. The GPU program samples only the bundled wallpaper. Text, attachments and controls stay in the DOM. Six overlapping wave packets share a frame callback and a scissored draw. A passive touch listener preserves scrolling. Reduced motion, backgrounding and resize stop the effect. Without WebGL a 2D canvas draws light rings.

Keep press and release behavior in motion.css and motion.js. The selection cursor is transient and the checkmark follows the native value. Interaction references include [toskaUI selectors](https://github.com/TangfanOvO/toskaUI/blob/main/materials/cloud/src/comps/select.js) and [fuyue motion](https://github.com/TangfanOvO/fuyue/blob/main/packages/ui/src/motion.ts).

For [soft button](https://github.com/TangfanOvO/toskaUI/blob/main/materials/cloud/src/comps/button.js) and [loading](https://github.com/TangfanOvO/toskaUI/blob/main/materials/cloud/src/comps/button-styles.js) feedback, sample the initial contact once. Native active state handles cancellation. Only the busy send button loops, tied to the request lifecycle. No per-button drawing surfaces or animation timers are required.
