CREATE TABLE reservations (
    performance INTEGER NOT NULL CHECK (typeof(performance) = 'integer' AND performance BETWEEN 1 AND 2147483647),
    seat INTEGER NOT NULL CHECK (typeof(seat) = 'integer' AND seat BETWEEN 1 AND 2147483647),
    owner INTEGER NOT NULL CHECK (typeof(owner) = 'integer' AND owner BETWEEN 1 AND 2147483647),
    PRIMARY KEY (performance, seat)
) WITHOUT ROWID;
