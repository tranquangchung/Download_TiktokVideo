export default {
  async fetch(request, env) {
    try {
      return await env.RELAY.get(env.RELAY.idFromName("main")).fetch(request);
    } catch {
      return new Response("The download server is offline. Please try again later.", {
        status: 503, headers: { "Content-Type": "text/plain; charset=utf-8" },
      });
    }
  },
};
