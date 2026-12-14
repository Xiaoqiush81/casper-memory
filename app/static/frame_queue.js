// Stream chunks share one DOM update per frame. Completion owns cancellation.
export function frameQueue(write) {
  let frame = null;
  let pending = "";
  function flush() {
    frame = null;
    const text = pending;
    pending = "";
    if (text) write(text);
  }
  return {
    push(text) {
      pending += text;
      if (frame === null) frame = requestAnimationFrame(flush);
    },
    cancel() {
      if (frame !== null) cancelAnimationFrame(frame);
      frame = null;
      pending = "";
    },
  };
}
