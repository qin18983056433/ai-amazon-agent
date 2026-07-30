ALTER TABLE image_history
ADD COLUMN IF NOT EXISTS folder_id INTEGER NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM information_schema.table_constraints
        WHERE constraint_name = 'image_history_folder_id_fkey'
    ) THEN
        ALTER TABLE image_history
        ADD CONSTRAINT image_history_folder_id_fkey
        FOREIGN KEY (folder_id) REFERENCES image_folders(id);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_image_history_folder_id ON image_history(folder_id);
