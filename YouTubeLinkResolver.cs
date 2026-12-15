namespace MusicBeePlugin
{
    using System;
    using System.Collections.Concurrent;
    using System.Net;
    using System.Net.Http;
    using System.Text.RegularExpressions;
    using System.Threading.Tasks;

    /// <summary>
    /// Looks up the YouTube URL attached to a Last.fm track page.
    /// This follows the same page-data approach used by LastFMRichPresence:
    /// read the track page and extract its data-youtube-url attribute.
    /// </summary>
    internal static class YouTubeLinkResolver
    {
        private sealed class CacheEntry
        {
            public string Url { get; set; }
            public DateTime ExpiresUtc { get; set; }
        }

        private static readonly ConcurrentDictionary<string, CacheEntry> Cache =
            new ConcurrentDictionary<string, CacheEntry>(StringComparer.OrdinalIgnoreCase);

        private static readonly HttpClient Client = CreateClient();

        private static HttpClient CreateClient()
        {
            var handler = new HttpClientHandler
            {
                AutomaticDecompression = DecompressionMethods.GZip | DecompressionMethods.Deflate
            };

            var client = new HttpClient(handler)
            {
                Timeout = TimeSpan.FromSeconds(8)
            };
            client.DefaultRequestHeaders.UserAgent.ParseAdd(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36 DiscordBee"
            );
            return client;
        }

        public static async Task<string> FindAsync(string artist, string trackTitle)
        {
            if (string.IsNullOrWhiteSpace(artist) || string.IsNullOrWhiteSpace(trackTitle))
            {
                return null;
            }

            artist = artist.Trim();
            trackTitle = trackTitle.Trim();
            string cacheKey = artist + "\n" + trackTitle;

            if (Cache.TryGetValue(cacheKey, out CacheEntry cached)
                && cached.ExpiresUtc > DateTime.UtcNow)
            {
                return cached.Url;
            }

            string artistSegment = EscapeLastFmSegment(artist);
            string trackSegment = EscapeLastFmSegment(trackTitle);
            string trackPageUrl =
                "https://www.last.fm/music/" + artistSegment + "/_/" + trackSegment;

            try
            {
                using (HttpResponseMessage response = await Client.GetAsync(trackPageUrl).ConfigureAwait(false))
                {
                    if (!response.IsSuccessStatusCode)
                    {
                        CacheResult(cacheKey, null, TimeSpan.FromMinutes(10));
                        return null;
                    }

                    string html = await response.Content.ReadAsStringAsync().ConfigureAwait(false);
                    Match match = Regex.Match(
                        html,
                        @"data-youtube-url\s*=\s*(?:""(?<url>[^""]+)""|'(?<url>[^']+)')",
                        RegexOptions.IgnoreCase
                    );

                    if (!match.Success)
                    {
                        CacheResult(cacheKey, null, TimeSpan.FromMinutes(15));
                        return null;
                    }

                    string candidate = WebUtility.HtmlDecode(match.Groups["url"].Value);
                    if (!Uri.TryCreate(candidate, UriKind.Absolute, out Uri youtubeUri)
                        || !IsYouTubeHost(youtubeUri.Host))
                    {
                        CacheResult(cacheKey, null, TimeSpan.FromMinutes(15));
                        return null;
                    }

                    string result = youtubeUri.ToString();
                    CacheResult(cacheKey, result, TimeSpan.FromHours(12));
                    return result;
                }
            }
            catch
            {
                // Network errors and Last.fm layout changes should not break DiscordBee.
                CacheResult(cacheKey, null, TimeSpan.FromMinutes(5));
                return null;
            }
        }

        private static string EscapeLastFmSegment(string value)
        {
            // Last.fm commonly represents spaces as '+' in track URL path segments.
            return Uri.EscapeDataString(value).Replace("%20", "+");
        }

        private static bool IsYouTubeHost(string host)
        {
            return host.Equals("youtu.be", StringComparison.OrdinalIgnoreCase)
                || host.Equals("youtube.com", StringComparison.OrdinalIgnoreCase)
                || host.EndsWith(".youtube.com", StringComparison.OrdinalIgnoreCase);
        }

        private static void CacheResult(string key, string url, TimeSpan lifetime)
        {
            Cache[key] = new CacheEntry
            {
                Url = url,
                ExpiresUtc = DateTime.UtcNow.Add(lifetime)
            };
        }
    }
}
