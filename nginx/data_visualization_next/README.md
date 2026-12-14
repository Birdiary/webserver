# Birdiary dashboard (Vite + React)

The React dashboard served under `/view`.

## Development

Usually started with the whole stack (`docker-compose --file docker-compose-dev.yml up`) as the `ui` service:
http://localhost:8080/view (through nginx) or http://localhost:3001/view (Vite directly).

Standalone, in this folder:

- `npm start` – Vite dev server on port 3001 with hot reload
- `npm run build` – production build into `dist/`
- `npm test` – Vitest (specs under `src/**/*.test.jsx`)

The API URL comes from `public/config.js` (dev default `http://localhost:8080/api`; the prod image overwrites it with `/api`).

## Production

`nginx/Dockerfile` builds this app and serves it with nginx. The build needs
`VITE_SECRET_KEY` and `VITE_SECRET_IV` (equal to `AES_KEY`/`AES_IV` in `server.env`),
either as build args or in the untracked file `.env.production.local`. The build fails without them.
