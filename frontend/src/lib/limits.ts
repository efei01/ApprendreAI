// Must equal MAX_INPUT_CHARS in backend/app/schemas/analysis.py (the backend enforces it;
// this only gives faster feedback). backend/tests/test_limits_sync.py fails if they differ.
export const MAX_INPUT_CHARS = 2000;
