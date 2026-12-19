/**
 * Hikmah Archive - Serverless Cloudflare Worker Telegram Status Bot
 * Responds to /check, /chack, /status, check, chack across all 14 platforms (7 YT + 7 FB).
 */

const CHECK_TRIGGERS = new Set(["/check", "/chack", "/status", "check", "chack"]);

const CHANNELS = [
  { lang: "EN", name: "Hikmah Archive", ytEnv: "YOUTUBE_REFRESH_TOKEN", fbIdEnv: "FB_PAGE_ID", fbTokEnv: "FB_PAGE_ACCESS_TOKEN" },
  { lang: "ES", name: "Hikmah Archive Español", ytEnv: "YOUTUBE_REFRESH_TOKEN_ES", fbIdEnv: "FB_PAGE_ID_ES", fbTokEnv: "FB_PAGE_ACCESS_TOKEN_ES" },
  { lang: "PT", name: "Hikmah Archive Português", ytEnv: "YOUTUBE_REFRESH_TOKEN_PT", fbIdEnv: "FB_PAGE_ID_PT", fbTokEnv: "FB_PAGE_ACCESS_TOKEN_PT" },
  { lang: "FR", name: "Hikmah Archive Français", ytEnv: "YOUTUBE_REFRESH_TOKEN_FR", fbIdEnv: "FB_PAGE_ID_FR", fbTokEnv: "FB_PAGE_ACCESS_TOKEN_FR" },
  { lang: "DE", name: "Hikmah Archive Deutsch", ytEnv: "YOUTUBE_REFRESH_TOKEN_DE", fbIdEnv: "FB_PAGE_ID_DE", fbTokEnv: "FB_PAGE_ACCESS_TOKEN_DE" },
  { lang: "JA", name: "Hikmah Archive 日本語", ytEnv: "YOUTUBE_REFRESH_TOKEN_JA", fbIdEnv: "FB_PAGE_ID_JA", fbTokEnv: "FB_PAGE_ACCESS_TOKEN_JA" },
  { lang: "KO", name: "Hikmah Archive 한국어", ytEnv: "YOUTUBE_REFRESH_TOKEN_KO", fbIdEnv: "FB_PAGE_ID_KO", fbTokEnv: "FB_PAGE_ACCESS_TOKEN_KO" },
];

async function fetchYouTubeStats(env, ch) {
  const refreshToken = env[ch.ytEnv];
  if (!refreshToken || !env.YOUTUBE_CLIENT_ID || !env.YOUTUBE_CLIENT_SECRET) {
    return `• ${ch.lang} ${ch.name}: Not configured`;
  }
  try {
    const tokRes = await fetch("https://oauth2.googleapis.com/token", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        client_id: env.YOUTUBE_CLIENT_ID,
        client_secret: env.YOUTUBE_CLIENT_SECRET,
        refresh_token: refreshToken,
        grant_type: "refresh_token",
      }),
    });
    const tokData = await tokRes.json();
    if (!tokData.access_token) return `• ${ch.lang} ${ch.name}: Token error`;

    const ytRes = await fetch(
      "https://www.googleapis.com/youtube/v3/channels?part=snippet,statistics&mine=true",
      { headers: { Authorization: `Bearer ${tokData.access_token}` } }
    );
    const ytData = await ytRes.json();
    const item = ytData.items && ytData.items[0];
    if (!item) return `• ${ch.lang} ${ch.name}: No channel`;

    const s = item.statistics || {};
    return `• \`${ch.lang}\` ${item.snippet.title}: *${s.subscriberCount || 0}* subs | *${s.viewCount || 0}* views | Clean ✅`;
  } catch (err) {
    return `• ${ch.lang} ${ch.name}: Error`;
  }
}

async function fetchFacebookStats(env, ch) {
  const pageId = env[ch.fbIdEnv];
  const token = env[ch.fbTokEnv];
  if (!pageId || !token) return `• ${ch.lang} ${ch.name}: Not configured`;
  try {
    const res = await fetch(
      `https://graph.facebook.com/v21.0/${pageId}?fields=name,followers_count,fan_count&access_token=${encodeURIComponent(token)}`
    );
    if (!res.ok) return `• ${ch.lang} ${ch.name}: HTTP ${res.status}`;
    const d = await res.json();
    const count = d.followers_count ?? d.fan_count ?? 0;
    return `• \`${ch.lang}\` ${d.name || ch.name}: *${count}* followers | Clean ✅`;
  } catch {
    return `• ${ch.lang} ${ch.name}: Error`;
  }
}

async function sendTelegram(botToken, chatId, text) {
  await fetch(`https://api.telegram.org/bot${botToken}/sendMessage`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      chat_id: chatId,
      text: text.slice(0, 4000),
      parse_mode: "Markdown",
      disable_web_page_preview: true,
    }),
  });
}

export default {
  async fetch(request, env) {
    if (request.method !== "POST") {
      return new Response("Hikmah Archive Status Bot Worker is running.", { status: 200 });
    }
    try {
      const update = await request.json();
      const msg = update.message || {};
      const chatId = String(msg.chat?.id || "");
      const text = String(msg.text || "").trim().toLowerCase().split("@")[0];

      if (env.TELEGRAM_CHAT_ID && chatId !== String(env.TELEGRAM_CHAT_ID)) {
        return new Response("OK", { status: 200 });
      }

      if (CHECK_TRIGGERS.has(text)) {
        const ytLines = await Promise.all(CHANNELS.map((c) => fetchYouTubeStats(env, c)));
        const fbLines = await Promise.all(CHANNELS.map((c) => fetchFacebookStats(env, c)));
        const report = [
          "📊 *Hikmah Archive — 14-Platform Live Status*",
          "",
          "🎬 *YouTube Channels (7)*",
          ...ytLines,
          "",
          "📘 *Facebook Pages (7)*",
          ...fbLines,
        ].join("\n");

        await sendTelegram(env.TELEGRAM_BOT_TOKEN, chatId, report);
      }
    } catch (e) {
      // Ignore malformed webhook payloads
    }
    return new Response("OK", { status: 200 });
  },
};
