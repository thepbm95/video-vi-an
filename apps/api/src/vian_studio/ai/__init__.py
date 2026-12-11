"""Provider-neutral AI layer: the `AiProvider` protocol, its neutral errors and the factory that
picks the adapter named by `Settings.ai_provider`. Adapters live next to it (the Claude Code CLI
one is `vian_studio.ai.claude_cli`)."""
