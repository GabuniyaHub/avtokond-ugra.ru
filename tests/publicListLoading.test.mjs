import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const html = readFileSync(new URL('../public/pages/bus.data.form.html', import.meta.url), 'utf8');
const source = html.slice(html.indexOf('async function loadData('), html.indexOf('// Рендер таблицы'));

function setup(fetch) {
    const timers = new Map();
    const classes = () => ({ add() {}, remove() {} });
    const context = vm.createContext({
        AbortController, console: { error() {} }, fetch,
        activeLoadController: null, currentRecords: [],
        refreshBtn: { disabled: false }, refreshText: { textContent: '' },
        refreshSpinner: { classList: classes() }, tbody: { innerHTML: '' },
        showToast() {}, renderTable(records) { context.rendered = records; },
        setTimeout(callback) { const id = timers.size + 1; timers.set(id, callback); return id; },
        clearTimeout(id) { timers.delete(id); }
    });
    vm.runInContext(source, context);
    return { context, timers };
}

for (const stage of ['request', 'response body']) {
    test(`a stalled ${stage} exits loading and allows retry`, async () => {
        const { context, timers } = setup((url, options) => {
            assert.equal(options.cache, 'no-store');
            const stalled = () => new Promise((resolve, reject) => {
                if (options.signal.aborted) { reject(new Error('Aborted')); return; }
                options.signal.addEventListener('abort', () => reject(new Error('Aborted')), { once: true });
            });
            return stage === 'request' ? stalled() : Promise.resolve({ ok: true, json: stalled });
        });
        const pending = context.loadData();
        await Promise.resolve();
        assert.equal(context.refreshBtn.disabled, true);
        [...timers.values()][0]();
        await pending;
        assert.equal(context.refreshBtn.disabled, false);
        assert.equal(context.refreshText.textContent, 'Обновить');
        assert.match(context.tbody.innerHTML, /Сервер долго не отвечает/);
        assert.equal(timers.size, 0);
        context.fetch = async () => ({ ok: true, json: async () => [{ regNumber: 'А024ЕА186' }] });
        await context.loadData();
        assert.equal(context.rendered[0].regNumber, 'А024ЕА186');
    });
}

test('an older request cannot unlock a newer request or overwrite its result', async () => {
    let complete;
    let calls = 0;
    const { context } = setup((url, options) => {
        calls++;
        if (calls === 1) return new Promise((resolve, reject) => options.signal.addEventListener('abort', () => reject(new Error('Aborted'))));
        return new Promise(resolve => { complete = () => resolve({ ok: true, json: async () => [{ id: 2 }] }); });
    });
    const oldRequest = context.loadData();
    const newRequest = context.loadData();
    await oldRequest;
    assert.equal(context.refreshBtn.disabled, true);
    complete();
    await newRequest;
    assert.equal(context.refreshBtn.disabled, false);
    assert.equal(context.rendered[0].id, 2);
});
