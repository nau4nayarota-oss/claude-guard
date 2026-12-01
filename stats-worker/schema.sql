-- одна строка на установку в день: так считаются активные за день/неделю/месяц
CREATE TABLE IF NOT EXISTS pings (
    day TEXT NOT NULL,  -- дата по UTC, YYYY-MM-DD
    id  TEXT NOT NULL,  -- случайный ID установки (uuid4 hex), к человеку и ПК не привязан
    v   TEXT NOT NULL,  -- версия программы
    PRIMARY KEY (day, id)
);
