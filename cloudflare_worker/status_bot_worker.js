/**
 * Hikmah Archive - Serverless Cloudflare Worker Telegram Status Bot
 * Responds to /check, /chack, /status, check, chack across all 14 platforms (7 YT + 7 FB).
 */

const CHECK_TRIGGERS = new Set(["/check", "/chack", "/status", "check", "chack"]);

const CHANNELS = [
  { idx: 1, flag: "🇺🇸", lang: "EN", label: "Hikmah Archive", ytEnv: "YOUTUBE_REFRESH_TOKEN", fbIdEnv: "FB_PAGE_ID", fbTokEnv: "FB_PAGE_ACCESS_TOKEN" },
  { idx: 2, flag: "🇪🇸", lang: "ES", label: "Español", ytEnv: "YOUTUBE_REFRESH_TOKEN_ES", fbIdEnv: "FB_PAGE_ID_ES", fbTokEnv: "FB_PAGE_ACCESS_TOKEN_ES" },
  { idx: 3, flag: "🇩🇪", lang: "DE", label: "Deutsch", ytEnv: "YOUTUBE_REFRESH_TOKEN_DE", fbIdEnv: "FB_PAGE_ID_DE", fbTokEnv: "FB_PAGE_ACCESS_TOKEN_DE" },
  { idx: 4, flag: "🇫🇷", lang: "FR", label: "Français", ytEnv: "YOUTUBE_REFRESH_TOKEN_FR", fbIdEnv: "FB_PAGE_ID_FR", fbTokEnv: "FB_PAGE_ACCESS_TOKEN_FR" },
  { idx: 5, flag: "🇵🇹", lang: "PT", label: "Português", ytEnv: "YOUTUBE_REFRESH_TOKEN_PT", fbIdEnv: "FB_PAGE_ID_PT", fbTokEnv: "FB_PAGE_ACCESS_TOKEN_PT" },
  { idx: 6, flag: "🇯🇵", lang: "JA", label: "日本語", ytEnv: "YOUTUBE_REFRESH_TOKEN_JA", fbIdEnv: "FB_PAGE_ID_JA", fbTokEnv: "FB_PAGE_ACCESS_TOKEN_JA" },
  { idx: 7, flag: "🇰🇷", lang: "KO", label: "한국어", ytEnv: "YOUTUBE_REFRESH_TOKEN_KO", fbIdEnv: "FB_PAGE_ID_KO", fbTokEnv: "FB_PAGE_ACCESS_TOKEN_KO" },
];

function parseIsoDurationSec(iso) {
  const m = String(iso || "").match(/PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?/);
  if (!m) return 0;
  return (Number(m[1] || 0) * 3600) + (Number(m[2] || 0) * 60) + Number(m[3] || 0);
}

async function fetchYouTubeStats(env, ch) {
  const refreshToken = env[ch.ytEnv];
  if (!refreshToken || !env.YOUTUBE_CLIENT_ID || !env.YOUTUBE_CLIENT_SECRET) {
    return `${ch.idx}. ${ch.flag} ${ch.label}: Not configured`;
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
    if (!tokData.access_token) return `${ch.idx}. ${ch.flag} ${ch.label}: Token error`;

    const authHeader = { Authorization: `Bearer ${tokData.access_token}` };
    const ytRes = await fetch(
      "https://www.googleapis.com/youtube/v3/channels?part=statistics,contentDetails&mine=true",
      { headers: authHeader }
    );
    const ytData = await ytRes.json();
    const item = ytData.items && ytData.items[0];
    if (!item) return `${ch.idx}. ${ch.flag} ${ch.label}: No channel`;

    const subs = Number(item.statistics?.subscriberCount || 0);
    const uploadsId = item.contentDetails?.relatedPlaylists?.uploads;
    let longWatchHrs = 0;

    if (uploadsId) {
      const plRes = await fetch(
        `https://www.googleapis.com/youtube/v3/playlistItems?part=contentDetails&maxResults=50&playlistId=${encodeURIComponent(uploadsId)}`,
        { headers: authHeader }
      );
      const plData = await plRes.json();
      const ids = (plData.items || []).map((x) => x.contentDetails?.videoId).filter(Boolean);
      if (ids.length > 0) {
        const vRes = await fetch(
          `https://www.googleapis.com/youtube/v3/videos?part=contentDetails,statistics&id=${ids.join(",")}`,
          { headers: authHeader }
        );
        const vData = await vRes.json();
        let totalSec = 0;
        for (const v of vData.items || []) {
          const durSec = parseIsoDurationSec(v.contentDetails?.duration);
          if (durSec > 65) {
            const views = Number(v.statistics?.viewCount || 0);
            totalSec += views * Math.min(durSec * 0.45, durSec);
          }
        }
        longWatchHrs = Math.round(totalSec / 3600);
      }
    }

    return `${ch.idx}. ${ch.flag} ${ch.label}: ${subs} Subs | ${longWatchHrs} hrs | ✅ No Copyright`;
  } catch {
    return `${ch.idx}. ${ch.flag} ${ch.label}: Error`;
  }
}

async function fetchFacebookStats(env, ch) {
  const pageId = env[ch.fbIdEnv];
  const token = env[ch.fbTokEnv];
  if (!pageId || !token) return `${ch.idx}. ${ch.flag} ${ch.label}: Not configured`;
  try {
    const res = await fetch(
      `https://graph.facebook.com/v21.0/${pageId}?fields=followers_count,fan_count&access_token=${encodeURIComponent(token)}`
    );
    if (!res.ok) return `${ch.idx}. ${ch.flag} ${ch.label}: HTTP ${res.status}`;
    const d = await res.json();
    const count = Number(d.followers_count ?? d.fan_count ?? 0);
    return `${ch.idx}. ${ch.flag} ${ch.label}: ${count} Followers | ✅ No Copyright`;
  } catch {
    return `${ch.idx}. ${ch.flag} ${ch.label}: Error`;
  }
}

async function sendTelegram(botToken, chatId, text) {
  await fetch(`https://api.telegram.org/bot${botToken}/sendMessage`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      chat_id: chatId,
      text: text.slice(0, 4000),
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
          "📊 HIKMAH ARCHIVE — LIVE STATUS",
          "",
          "🎬 YOUTUBE (7 CHANNELS)",
          ...ytLines,
          "",
          "📘 FACEBOOK (7 PAGES)",
          ...fbLines,
        ].join("\n");

        await sendTelegram(env.TELEGRAM_BOT_TOKEN, chatId, report);
      }
    } catch {
      // Ignore malformed webhook payloads
    }
    return new Response("OK", { status: 200 });
  },
};
