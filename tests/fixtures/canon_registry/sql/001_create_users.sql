-- migration: 001_create_users
CREATE TABLE users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL
);
