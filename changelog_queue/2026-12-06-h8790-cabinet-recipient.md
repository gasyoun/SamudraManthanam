- **2026-12-06 — H8790 cabinet reverse-proxy assertion (Samudra receiving side)**

  Added `web/app/cabinet_proxy.py`: an HTTP gate for the same-host Systema
  cabinet reverse proxy. A request with `X-Systema-Cabinet-Request: v1` must
  present a 64-lowercase-hex `X-Systema-User-Id`, a unix-seconds
  `X-Systema-Proxy-Timestamp` inside a 60-second past/future window, and a
  constant-time-verified hex HMAC-SHA256 `X-Systema-Proxy-Sig` over exactly
  `ref|timestamp|UPPERCASE_METHOD`, keyed by the new nonempty
  `SAMUDRA_PROXY_SECRET` setting. Invalid marked requests get one generic 403
  before routing, with no assertion values logged and no handler call; valid
  ones keep existing routing and receive only
  `X-Systema-Cabinet-Verified: v1` (non-cacheable). Requests without the
  marker remain ordinary public requests with no trusted identity, capability,
  session, route or data change. New `web/tests/test_cabinet_proxy.py` covers
  the full accept/refuse matrix with dummy secrets; the trust boundary is
  documented in `web/IDENTITY_TRUST_CONTRACT.md` §6.
