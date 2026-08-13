# Security

- Cookies, proxy credentials, checkpoints and parser results are runtime data and must never be committed.
- Pass the account session through `AVITO_COOKIE` or a local `.env` file.
- Keep proxy files outside the repository and provide them with `--proxy-file`.
- Use separate sessions and proxy pools for separate workers.
- Revoke and replace any credential that was accidentally published.

Please use the toolkit only for data you are authorized to access and in accordance with the service terms and applicable law.
