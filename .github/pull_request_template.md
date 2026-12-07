## Summary

<!-- What does this change and why? Link the related issue, e.g. "Closes #12". -->

## How it was tested

<!-- Commands run, manual steps, sample documents used. -->

## Checklist

- [ ] Checks pass locally (`ruff check .`, `ruff format --check .`, `pytest`, `alembic check`, `npm run build`, `npm test`)
- [ ] Schema changes include a reviewed Alembic migration
- [ ] New API routes are classified in `backend/tests/test_tenant_isolation.py`
- [ ] New UI text is added in both English and Arabic (`frontend/src/i18n/messages.ts`)
- [ ] Documentation updated where behaviour changed
- [ ] Screenshots attached for UI changes (English and Arabic if layout is affected)
