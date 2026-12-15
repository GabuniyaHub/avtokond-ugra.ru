import { test } from 'node:test';
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { publicRegistry } from '../src/services/publicRegistry.ts';

test('public list merges registries, deduplicates, follows edits and deletes, exposes only public fields', () => {
    const directory = mkdtempSync(join(tmpdir(), 'public-registry-'));
    const path = join(directory, 'database.sqlite');
    const db = new DatabaseSync(path);
    try {
        db.exec(`CREATE TABLE vehicles(id INTEGER,brand TEXT,model TEXT,category TEXT,owner TEXT,reg_number TEXT,vin TEXT);
            CREATE TABLE inspections(id INTEGER,vehicle_id INTEGER,datetime TEXT,status TEXT);
            INSERT INTO vehicles VALUES(1,'ПАЗ','423470-04','D/M3','Комитет','Е276РН186','private-vin');
            INSERT INTO inspections VALUES(1,1,'2026-12-17T09:00','scheduled');
            INSERT INTO inspections VALUES(2,1,'2026-12-24T08:00','cancelled');`);
        const old = [{id:1,model:'old',category:'D',datetime:'2026-12-17 09:00:00',owner:'old',regNumber:'Е276РН186'},
            {id:2,model:'ГАЗ',category:'D',datetime:'2026-12-17T08:00',owner:'Другой',regNumber:'А115ВЕ186'}];
        let rows = publicRegistry(old, path);
        assert.equal(rows.length, 2);
        assert.equal(rows[0].model, 'ПАЗ 423470-04');
        assert.equal(rows[0].id, -1);
        assert.equal(rows[1].id, 2);
        assert.equal('vin' in rows[0], false);
        db.exec("UPDATE vehicles SET owner='Изменённый собственник'");
        assert.equal(publicRegistry([], path)[0].owner, 'Изменённый собственник');
        db.exec('DELETE FROM inspections');
        assert.deepEqual(publicRegistry([], path), []);
    } finally { db.close(); rmSync(directory, { recursive:true }); }
});
