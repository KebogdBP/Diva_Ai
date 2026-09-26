# ADR-0014: bounded direct chat with free-first routing

- Status: Accepted
- Date: 2026-09-26

## Context

Diva already supports grounded questions about transcripts and comments, but users also need a
normal conversation that does not depend on a previously uploaded material. In Telegram private
chats plain text can be delivered directly. In privacy-enabled groups the reliable entry point is a
bot command or a reply to the bot; requiring a long `@username` on every turn is poor UX.

Document analysis and casual conversation have different output contracts. The existing structured
adapter requires strict JSON, while a direct conversation only needs bounded plain text. Reusing
strict structured output caused a live Groq request to be rejected even though its normal Chat
Completions endpoint was healthy.

At decision time, Groq documents a free-plan limit of 1,000 requests and 200,000 tokens per day for
`openai/gpt-oss-20b`, with a 131,072-token model context. Cloudflare Workers AI includes 10,000 free
neurons per day. Gemini offers free-tier text inference but states that free-tier content may be used
to improve Google products. Sources:
[Groq rate limits](https://console.groq.com/docs/rate-limits),
[Groq models](https://console.groq.com/docs/models),
[Cloudflare Workers AI pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/),
[Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing).

## Decision

1. Add a provider-neutral `ChatModelProvider` contract and a plain OpenAI-compatible Chat
   Completions adapter. Structured analysis keeps its existing `LanguageModelProvider` contract.
2. Route direct conversation through Groq first, then Cloudflare Workers AI, Gemini and OpenRouter
   DeepSeek. Groq GPT-OSS uses `reasoning_effort=low` so a casual answer does not waste its bounded
   completion on hidden reasoning. Empty content is a provider failure and activates fallback.
   DeepSeek remains first for transcript, comment and document analysis.
3. In private chats, non-command text without a URL starts or continues direct chat. In groups,
   replying to any Diva message starts the mode without a command or username. `/diva` remains a
   menu-based alternative and starts selective `ForceReply`; `/diva <question>` answers immediately.
   Mentions are also accepted when Telegram delivers them. `/newchat` clears history and
   `/endchat` exits the mode.
4. The shared conversation mode is one of general chat, comments or transcript. Starting one mode
   replaces the previous mode, so a plain message cannot be consumed by two AI contexts.
5. History is isolated by `(user_id, chat_id)`, expires after 30 minutes, retains at most 20 recent
   messages and 16,000 characters, and limits one user prompt to 4,000 characters. Telegram answers
   are split below the platform message limit.
6. Direct history is initially in memory. A process restart intentionally clears it; durable storage
   is deferred until there is a product requirement for conversations surviving deployments.

## Consequences

- Normal conversation primarily uses existing free quotas and does not spend the paid DeepSeek
  route while a free provider is available.
- A dedicated plain-text adapter avoids coupling conversational UX to JSON-schema support.
- Group members receive isolated context even inside the same group.
- Free-provider quotas are shared by the deployment; rate-limit responses automatically try the
  next configured route.
- In-memory context is simple and private-by-default, but users must start a new conversation after
  a service restart.
