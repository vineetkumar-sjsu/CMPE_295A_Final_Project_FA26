# API rate limits

Our REST API has two kinds of limits: a monthly call quota that depends on your plan, and a short-term rate limit that protects the service.

**Monthly quota.** Starter: 10,000 calls. Pro: 100,000. Team: 1,000,000. Lifetime Deal: 50,000. The quota resets on the first day of your billing month. You can see current usage in **Settings → API → Usage**. We email the workspace owner at 80% and 100% of the quota.

**Rate limit.** Every API key can make up to 10 requests per second, with bursts of up to 50. Requests over the limit receive **HTTP 429 Too Many Requests** with a `Retry-After` header giving the number of seconds to wait. Well-behaved clients should honour `Retry-After` and back off exponentially.

**Response headers.** Every response includes `X-RateLimit-Limit`, `X-RateLimit-Remaining` and `X-RateLimit-Reset` so you can pace requests.

**Need more?** Upgrading your plan raises the monthly quota immediately. The per-second rate limit is the same on every plan; if you have a legitimate need for a higher rate, open a support ticket describing your use case.

**Webhooks** do not count toward your quota.
