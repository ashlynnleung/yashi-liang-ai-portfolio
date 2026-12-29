-- ============================================================================
-- 005_password_login.sql  (batch 13: the simplest login)
-- A patient can create a profile with an email and a password and sign in again. The password is never stored: only a salted scrypt hash
-- ("scrypt$n$r$p$salt$hash"). Sample profiles have no password (NULL), so nobody can sign in to them with one. Idempotent.
-- ============================================================================
ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash TEXT;
