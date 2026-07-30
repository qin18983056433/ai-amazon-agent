CREATE TABLE IF NOT EXISTS image_task_batches (
    id SERIAL PRIMARY KEY,
    name VARCHAR(128) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'draft',
    model VARCHAR(64) NOT NULL DEFAULT 'gpt-image-2',
    default_quality VARCHAR(32) NOT NULL DEFAULT 'auto',
    default_size VARCHAR(32) NOT NULL DEFAULT '1024x1024',
    total_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    running_count INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    started_at TIMESTAMPTZ NULL,
    finished_at TIMESTAMPTZ NULL
);

CREATE INDEX IF NOT EXISTS idx_image_task_batches_created_by ON image_task_batches(created_by);
CREATE INDEX IF NOT EXISTS idx_image_task_batches_status ON image_task_batches(status);

CREATE TABLE IF NOT EXISTS image_task_batch_items (
    id SERIAL PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES image_task_batches(id) ON DELETE CASCADE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    prompt TEXT NOT NULL,
    images_json TEXT NOT NULL DEFAULT '[]',
    quality VARCHAR(32) NOT NULL DEFAULT 'auto',
    size VARCHAR(32) NOT NULL DEFAULT '1024x1024',
    model VARCHAR(64) NOT NULL DEFAULT 'gpt-image-2',
    n INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    error_message TEXT NULL,
    result_job_id INTEGER NULL REFERENCES image_jobs(id),
    flux_job_id VARCHAR(128) NULL,
    auto_generated_flux_job_id BOOLEAN NOT NULL DEFAULT FALSE,
    started_at TIMESTAMPTZ NULL,
    finished_at TIMESTAMPTZ NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_image_task_batch_items_batch_id ON image_task_batch_items(batch_id);
CREATE INDEX IF NOT EXISTS idx_image_task_batch_items_status ON image_task_batch_items(status);
CREATE INDEX IF NOT EXISTS idx_image_task_batch_items_result_job_id ON image_task_batch_items(result_job_id);
