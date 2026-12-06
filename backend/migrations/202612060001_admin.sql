-- Administration page: when each account was last seen and when it logged in. Sessions are deleted at logout and
-- after a day, so they cannot tell who came. Nothing about what was written is kept here.
ALTER TABLE users ADD COLUMN last_seen_at timestamptz;
UPDATE users u SET last_seen_at=(SELECT max(created_at) FROM sessions s WHERE s.user_id=u.id);

-- device: a coarse label taken from the browser ("Android", "Windows"...), never the full User-Agent nor the address.
CREATE TABLE logins (
    user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    device text NOT NULL DEFAULT ''
);
CREATE INDEX logins_by_date ON logins(created_at DESC);
INSERT INTO logins(user_id, created_at) SELECT user_id, created_at FROM sessions;
