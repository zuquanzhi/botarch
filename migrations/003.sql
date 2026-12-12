CREATE INDEX items_leased_by_bot ON items(bot_id,expires_at) WHERE state='leased';
