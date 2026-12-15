import { DatabaseSync } from 'node:sqlite';
import { existsSync } from 'node:fs';
import type { Buses } from '../types/types.js';

// Публичная таблица использует только те же реквизиты, что и прежний реестр.
// Закрытые документы, VIN, пользователи и результаты осмотров сюда не попадают.
export function publicRegistry(legacy: Buses[], path = process.env.TO_REGISTRY_DB || '/var/lib/autokond-to/database.sqlite'): Buses[] {
    if (!existsSync(path)) {
        if (process.env.TO_REGISTRY_DB) throw new Error('Configured registry database is unavailable');
        return legacy;
    }
    const db = new DatabaseSync(path, { readOnly: true });
    try {
        const current = db.prepare(`SELECT -i.id AS id,
            trim(v.brand || ' ' || v.model) AS model, v.category, i.datetime,
            v.owner, v.reg_number AS regNumber, i.datetime AS createdAt,
            i.datetime AS updatedAt
            FROM inspections i JOIN vehicles v ON v.id=i.vehicle_id
            WHERE i.status != 'cancelled'`).all() as unknown as Buses[];
        const key = (r: Buses) => r.regNumber.replace(/\s/g, '').toUpperCase() + '|' + r.datetime.replace(' ', 'T').slice(0, 16);
        const rows = new Map(legacy.map(r => [key(r), r]));
        for (const row of current) rows.set(key(row), row);
        return [...rows.values()].sort((a, b) => b.datetime.replace(' ', 'T').localeCompare(a.datetime.replace(' ', 'T')));
    } finally {
        db.close();
    }
}
