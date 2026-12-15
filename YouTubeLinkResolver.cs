namespace MusicBeePlugin
{
    using System;
    using System.Collections.Concurrent;
    using System.Net;
    using System.Net.Http;
    using System.Text.RegularExpressions;
    using System.Threading.Tasks;

    /// <summary>
    /// Reads the YouTube link attached to a Last.fm track page.
    /// Current Last.fm pages expose it via the header-new-playlink anchor;
    /// older markup may expose data-youtube-url or data-youtube-id.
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

        private static readonly Regex CurrentPlayLinkRegex = new Regex(
            @"class=""header-new-playlink""\s+href=""(?<url>[^""]+)""",
            RegexOptions.IgnoreCase | RegexOptions.Singleline | RegexOptions.Compiled);

        private static readonly Regex DataYoutubeUrlRegex = new Regex(
            @"data-youtube-url\s*=\s*(?:""(?<url>[^""]+)""|'(?<url>[^']+)')",
            RegexOptions.IgnoreCase | RegexOptions.Singleline | RegexOptions.Compiled);

        private static readonly Regex DataYoutubeIdRegex = new Regex(
            @"data-youtube-id\s*=\s*(?:""(?<id>[^""]+)""|'(?<id>[^']+)')",
            RegexOptions.IgnoreCase | RegexOptions.Singleline | RegexOptions.Compiled);

        private static HttpClient CreateClient()
        {
            var handler = new HttpClientHandler
            {
                AutomaticDecompression = DecompressionMethods.GZip
                    | DecompressionMethods.Deflate
            };

            var client = new HttpClient(handler)
            {
                Timeout = TimeSpan.FromSeconds(12)
            };

            client.DefaultRequestHeaders.UserAgent.ParseAdd(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36");
            client.DefaultRequestHeaders.Accept.ParseAdd(
                "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8");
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

            string trackPageUrl =
                "https://www.last.fm/music/" + EscapeLastFmSegment(artist)
                + "/_/" + EscapeLastFmSegment(trackTitle);

            try
            {
                using (HttpResponseMessage response = await Client.GetAsync(trackPageUrl).ConfigureAwait(false))
                {
                    if (!response.IsSuccessStatusCode)
                    {
                        System.Diagnostics.Debug.WriteLine(
                            "DiscordBee YouTube lookup: Last.fm returned HTTP " + (int)response.StatusCode);
                        CacheResult(cacheKey, null, TimeSpan.FromMinutes(2));
                        return null;
                    }

                    string html = await response.Content.ReadAsStringAsync().ConfigureAwait(false);
                    string candidate = ExtractCandidateUrl(html);
                    string youtubeUrl = NormalizeYouTubeUrl(candidate, trackPageUrl);

                    if (youtubeUrl == null)
                    {
                        System.Diagnostics.Debug.WriteLine(
                            "DiscordBee YouTube lookup: no YouTube video link found on " + trackPageUrl);
                        CacheResult(cacheKey, null, TimeSpan.FromMinutes(2));
                        return null;
                    }

                    CacheResult(cacheKey, youtubeUrl, TimeSpan.FromHours(12));
                    return youtubeUrl;
                }
            }
            catch (Exception ex)
            {
                System.Diagnostics.Debug.WriteLine("DiscordBee YouTube lookup failed: " + ex.Message);
                CacheResult(cacheKey, null, TimeSpan.FromMinutes(2));
                return null;
            }
        }

        private static string ExtractCandidateUrl(string html)
        {
            if (string.IsNullOrEmpty(html))
            {
                return null;
            }

            // Current Last.fm markup (also used by yt-dlp's Last.fm extractor).
            Match match = CurrentPlayLinkRegex.Match(html);
            if (match.Success)
            {
                return match.Groups["url"].Value;
            }

            // Backward compatibility with older Last.fm markup.
            match = DataYoutubeUrlRegex.Match(html);
            if (match.Success)
            {
                return match.Groups["url"].Value;
            }

            match = DataYoutubeIdRegex.Match(html);
            if (match.Success)
            {
                return "https://www.youtube.com/watch?v=" + match.Groups["id"].Value;
            }

            return null;
        }

        private static string NormalizeYouTubeUrl(string candidate, string pageUrl)
        {
            if (string.IsNullOrWhiteSpace(candidate))
            {
                return null;
            }

            candidate = WebUtility.HtmlDecode(candidate.Trim());
            if (!Uri.TryCreate(new Uri(pageUrl), candidate, out Uri youtubeUri))
            {
                return null;
            }

            if (!IsYouTubeHost(youtubeUri.Host))
            {
                return null;
            }

            return youtubeUri.ToString();
        }

        private static string EscapeLastFmSegment(string value)
        {
            return Uri.EscapeDataString(value).Replace("%20", "+");
        }

        private static bool IsYouTubeHost(string host)
        {
            return host.Equals("youtu.be", StringComparison.OrdinalIgnoreCase)
                || host.Equals("youtube.com", StringComparison.OrdinalIgnoreCase)
                || host.EndsWith(".youtube.com", StringComparison.OrdinalIgnoreCase)
                || host.Equals("youtube-nocookie.com", StringComparison.OrdinalIgnoreCase)
                || host.EndsWith(".youtube-nocookie.com", StringComparison.OrdinalIgnoreCase);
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
