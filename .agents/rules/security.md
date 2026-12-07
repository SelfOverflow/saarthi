# Security & Zero-PII Isolation

Never read, grep, or inspect any of these blocked paths:
- `.env*`
- `**/.env*`
- `**/secrets/**`
- `**/*.pem`
- `**/*.key`
- `**/*.sqlite*`
- `**/fixtures/*sensitive*`

Before concluding any turn, run `saarthi verify`.
