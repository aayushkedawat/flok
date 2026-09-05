# Profile: Node.js (incl. NestJS / Next.js / Express / Angular)

**Detected via:** `package.json`

## Conventions

- Check `package.json` `dependencies`/`devDependencies` and any framework config file (`nest-cli.json`, `next.config.*`, `angular.json`) to identify the actual framework before assuming conventions.
- Match the existing module boundary style: NestJS modules/controllers/services, Next.js `app/`/`pages/` routing, Angular modules/components — extend the existing pattern rather than inventing a new one.
- TypeScript strictness: if `tsconfig.json` has `strict: true`, keep new code strict-clean; don't introduce `any` to route around type errors.
- Respect the existing package manager (check for `package-lock.json`, `yarn.lock`, or `pnpm-lock.yaml`) — don't mix lockfiles.

## Commands

- Install deps: `npm install` / `yarn` / `pnpm install` (match the existing lockfile).
- Lint: `npm run lint` if defined, else the project's ESLint config directly.
- Format: `npm run format` if defined, else Prettier if configured.
- Build: `npm run build` if defined.
- Tests: `npm test` — check `package.json` `scripts.test` for the actual runner (Jest, Vitest, Mocha).

## Testing

- Co-locate or mirror existing test placement (`*.spec.ts` beside source for Nest/Angular, `__tests__/` or `*.test.ts` for many Next/Express setups) — match what's already there.
- Use the project's existing test utilities/mocking library rather than adding a new one.
