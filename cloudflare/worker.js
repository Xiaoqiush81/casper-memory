const ORIGIN = "https://quirk-remold-cogwheel.ngrok-free.dev";

export default {
  async fetch(request) {
    const incomingUrl = new URL(request.url);
    const upstreamUrl = new URL(
      incomingUrl.pathname + incomingUrl.search,
      ORIGIN,
    );
    const upstreamRequest = new Request(upstreamUrl, request);
    upstreamRequest.headers.set("ngrok-skip-browser-warning", "1");

    const response = await fetch(upstreamRequest, {
      cf: { cacheEverything: false, cacheTtl: 0 },
    });
    const location = response.headers.get("location");
    if (!location || !location.startsWith(ORIGIN)) {
      return response;
    }

    const headers = new Headers(response.headers);
    headers.set("location", location.replace(ORIGIN, incomingUrl.origin));
    return new Response(response.body, {
      status: response.status,
      statusText: response.statusText,
      headers,
    });
  },
};
