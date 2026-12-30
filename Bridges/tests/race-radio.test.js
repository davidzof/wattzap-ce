import test from 'node:test';
import assert from 'node:assert/strict';
import { createRaceRadio, radioSituation, radioRiderName } from '../js/race-radio.js';

function fixture() {
  const classes = new Set();
  const element = { hidden: true, classList: {
    add: value => classes.add(value),
    remove: value => classes.delete(value),
    contains: value => classes.has(value)
  } };
  const textElement = { textContent: '' };
  let time = 0;
  const radio = createRaceRadio({ element, textElement, firstName: r => r.name, now: () => time });
  const race = { riders: [{ id: 0, x: 0 }, { id: 1, x: 10, name: 'Alice' }], events: [] };
  return { element, textElement, radio, race, setTime: t => { time = t; } };
}

test('reset and start clear the display without changing race state', () => {
  const f = fixture();
  const before = JSON.stringify(f.race);
  f.radio.start({ race: f.race, total: 2500, rank: 2 });
  assert.equal(f.element.hidden, true);
  assert.equal(JSON.stringify(f.race), before);
});

test('nearby attack produces radio message and expires its active class', () => {
  const f = fixture();
  f.radio.start({ race: f.race, total: 2500, rank: 2 });
  f.race.events.push({ rider: 1, type: 'attacking', t: 20 });
  f.radio.update({ race: f.race, total: 2500, rank: 2, step: 0.25 });
  assert.match(f.textElement.textContent, /Alice is attacking/);
  assert.equal(f.element.hidden, false);
  assert.equal(f.element.classList.contains('active'), true);
  f.setTime(7.6);
  f.radio.tick();
  assert.equal(f.element.classList.contains('active'), false);
  assert.equal(f.element.hidden, false); // allows CSS fade-out
});

test('announces one kilometre without repeating the announcement', () => {
  const f = fixture();
  f.race.riders[0].x = 1400; // Already inside 2 km, so only 1 km threshold is crossed.
  f.radio.start({ race: f.race, total: 2500, rank: 2 });
  f.race.riders[0].x = 1501;
  f.radio.update({ race: f.race, total: 2500, rank: 2, step: 0.25 });
  assert.match(f.textElement.textContent, /Flamme rouge/);
  f.race.riders[0].x = 1510;
  f.radio.update({ race: f.race, total: 2500, rank: 2, step: 0.25 });
  assert.match(f.textElement.textContent, /Flamme rouge/);
});

test('paused updates are silent and finish can override the existing message', () => {
  const f = fixture();
  f.radio.start({ race: f.race, total: 2500, rank: 2 });
  f.race.events.push({ rider: 1, type: 'attacking', t: 30 });
  f.radio.update({ race: f.race, total: 2500, rank: 2, step: 0.25, paused: true });
  assert.equal(f.element.hidden, true);
  f.radio.finish(3, 11);
  assert.match(f.textElement.textContent, /Finish! 3rd of 11/);
});

test('radio consumes events once and reset allows fresh race messages', () => {
  const f = fixture();
  f.radio.start({ race: f.race, total: 2500, rank: 2 });
  f.race.events.push({ rider: 1, type: 'attacking', t: 30 });
  f.radio.update({ race: f.race, total: 2500, rank: 2, step: 0.25 });
  f.radio.start({ race: f.race, total: 2500, rank: 2 });
  f.radio.update({ race: f.race, total: 2500, rank: 2, step: 0.25 });
  assert.match(f.textElement.textContent, /Alice is attacking/);
});

function configuredRace(riders, events = []) {
  const f = fixture();
  f.race.riders = [{ id: 0, x: 0, name: 'You' }, ...riders.map((r, i) => ({ id: i + 1, name: `AI${i + 1}`, ...r }))];
  f.race.events = events;
  f.radio.start({ race: f.race, total: 5000, rank: 2 });
  return f;
}

test('relaxed peloton tells detached rider to catch up, not to recover', () => {
  const f = configuredRace([{ x: 170 }, { x: 175 }, { x: 180 }, { x: 185 }],
    [{ rider: null, type: 'peloton tempo', detail: 'relaxed', t: 10 }]);
  f.radio.update({ race: f.race, total: 5000, rank: 5, step: 0.25 });
  assert.match(f.textElement.textContent, /close that gap/i);
  assert.doesNotMatch(f.textElement.textContent, /recover|breather/i);
});

test('relaxed peloton allows recovery advice when already in main group', () => {
  const f = configuredRace([{ x: 15 }, { x: 25 }, { x: 32 }],
    [{ rider: null, type: 'peloton tempo', detail: 'relaxed', t: 10 }]);
  f.radio.update({ race: f.race, total: 5000, rank: 4, step: 0.25 });
  assert.match(f.textElement.textContent, /pace has eased/i);
});

test('chasse patate recognises isolated rider between two groups', () => {
  const f = configuredRace([{ x: 70 }, { x: 80 }, { x: -65 }, { x: -75 }]);
  const state = radioSituation(f.race);
  assert.equal(state.between, true);
  assert.equal(state.gapAhead, 70);
  f.race.riders[1].x = 65;
  f.race.riders[2].x = 70;
  f.radio.update({ race: f.race, total: 5000, rank: 3, step: 0.25 });
  assert.match(f.textElement.textContent, /Chasse patate/i);
  assert.match(f.textElement.textContent, /bridge across/i);
});

test('wide chasse patate advises waiting for help', () => {
  const f = configuredRace([{ x: 180 }, { x: 190 }, { x: -65 }, { x: -75 }]);
  // The initial snapshot is detached, so the geometry must change to trigger it.
  f.race.riders[1].x = 185;
  f.race.riders[2].x = 195;
  f.radio.update({ race: f.race, total: 5000, rank: 3, step: 0.25 });
  assert.match(f.textElement.textContent, /wait for help/i);
});

test('attack far behind is not announced as dangerous', () => {
  const f = configuredRace([{ x: -200, name: 'Alice', strategy: 'opportunist' }],
    [{ rider: 1, type: 'attacking', t: 10 }]);
  f.radio.update({ race: f.race, total: 5000, rank: 2, step: 0.25 });
  assert.equal(f.element.hidden, true);
});

test('finisseur type is mentioned for a relevant attacking rider', () => {
  const f = configuredRace([{ x: 15, name: 'Alice', strategy: 'opportunist' }],
    [{ rider: 1, type: 'attacking', t: 10 }]);
  f.radio.update({ race: f.race, total: 5000, rank: 2, step: 0.25 });
  assert.match(f.textElement.textContent, /finisseur/i);
});

test('cooperation and refusal use race events, not proximity alone', () => {
  const f = configuredRace([{ x: 10, name: 'Alice' }]);
  f.radio.update({ race: f.race, total: 5000, rank: 2, step: 0.25 });
  assert.doesNotMatch(f.textElement.textContent, /working together/i);
  f.race.events.push({ rider: 1, type: 'cooperating', t: 1 });
  f.radio.update({ race: f.race, total: 5000, rank: 2, step: 0.25 });
  assert.match(f.textElement.textContent, /working together/i);
});

test('urgent final kilometres are announced once each', () => {
  const f = configuredRace([{ x: 10 }, { x: 15 }]);
  f.race.riders[0].x = 4002;
  f.radio.update({ race: f.race, total: 5000, rank: 3, step: 0.25 });
  assert.match(f.textElement.textContent, /Flamme rouge/i);
  f.race.riders[0].x = 4005;
  f.radio.update({ race: f.race, total: 5000, rank: 3, step: 0.25 });
  assert.match(f.textElement.textContent, /Flamme rouge/i);
});

test('radio remains read-only against mutable race snapshots', () => {
  const f = configuredRace([{ x: 80, strategy: 'chaser' }, { x: 90 }],
    [{ rider: 1, type: 'bridging', t: 4 }]);
  const before = JSON.stringify(f.race);
  for (let i = 0; i < 80; i++) f.radio.update({ race: f.race, total: 5000, rank: 3, step: 0.25 });
  assert.equal(JSON.stringify(f.race), before);
});

test('priority and cooldowns prevent repeated identical tactical alerts', () => {
  const f = configuredRace([{ x: 65 }, { x: 70 }, { x: -65 }, { x: -70 }]);
  f.radio.update({ race: f.race, total: 5000, rank: 3, step: 0.25 });
  assert.match(f.textElement.textContent, /Chasse patate/);
  const first = f.textElement.textContent;
  for (let i = 0; i < 80; i++) f.radio.update({ race: f.race, total: 5000, rank: 3, step: 0.25 });
  assert.equal(f.textElement.textContent, first);
});

test('final sprint gets urgent radio without requiring AI events', () => {
  const f = configuredRace([{ x: 4850 }, { x: 4840 }, { x: 4830 }]);
  f.race.riders[0].x = 4800;
  f.radio.start({ race: f.race, total: 5000, rank: 2 });
  f.race.riders[0].x = 4850;
  f.radio.update({ race: f.race, total: 5000, rank: 2, step: 0.25 });
  assert.match(f.textElement.textContent, /FULL GAS/);
});


test('race leader never receives move-up instruction in compact leading bunch', () => {
  const f = configuredRace([{ x: 100 }, { x: 99 }, { x: 98 }, { x: 97 }]);
  f.race.riders[0].x = 101;
  f.radio.start({ race: f.race, total: 5000, rank: 1 });
  // Move around at the front of a tightly spaced group, including positions
  // that are within 12 metres of the back of the group.
  f.race.riders[0].x = 105;
  let s = radioSituation(f.race);
  assert.equal(s.atFront, true);
  assert.equal(s.atBack, false);
  f.radio.update({ race: f.race, total: 5000, rank: 1, step: 0.25 });
  assert.doesNotMatch(f.textElement.textContent, /Remonte/i);
});

test('move-up advice requires actual rear position, never first place', () => {
  const f = configuredRace([{ x: 104 }, { x: 102 }, { x: 100 }, { x: 98 }]);
  f.race.riders[0].x = 105;
  f.radio.start({ race: f.race, total: 5000, rank: 1 });
  f.race.riders[0].x = 97;
  const s = radioSituation(f.race);
  assert.equal(s.atBack, true);
  assert.equal(s.atFront, false);
  // Inconsistent rank must still protect against advice to move up from first.
  f.radio.update({ race: f.race, total: 5000, rank: 1, step: 0.25 });
  assert.doesNotMatch(f.textElement.textContent, /Remonte/i);
  f.radio.reset();
  f.race.riders[0].x = 105;
  f.radio.start({ race: f.race, total: 5000, rank: 1 });
  f.race.riders[0].x = 97;
  f.radio.update({ race: f.race, total: 5000, rank: 5, step: 0.25 });
  assert.match(f.textElement.textContent, /Remonte/i);
});

test('a two-rider group cannot trigger the move-up alert', () => {
  const f = configuredRace([{ x: 100 }]);
  f.race.riders[0].x = 102;
  f.radio.start({ race: f.race, total: 5000, rank: 1 });
  f.race.riders[0].x = 99;
  assert.equal(radioSituation(f.race).atBack, false);
  f.radio.update({ race: f.race, total: 5000, rank: 2, step: 0.25 });
  assert.doesNotMatch(f.textElement.textContent, /Remonte/i);
});


test('radio mixes first and full rider names without changing the race', () => {
  const rider = { id: 4, name: 'Marlena Bruiser' };
  const firstName = r => r.name.split(' ')[0];
  const names = Array.from({ length: 100 }, (_, i) => radioRiderName(rider, firstName, 42, i, 'attacking'));
  assert.ok(names.includes('Marlena'), 'some announcements use the first name');
  assert.ok(names.includes('Marlena Bruiser'), 'some announcements use the full name');
  assert.deepEqual(names, Array.from({ length: 100 }, (_, i) => radioRiderName(rider, firstName, 42, i, 'attacking')));
  assert.equal(rider.name, 'Marlena Bruiser');
});

test('single-word rider names and missing names retain existing fallback', () => {
  const firstName = r => r.name?.split(' ')[0] || 'Unknown';
  assert.equal(radioRiderName({ id: 1, name: 'Alice' }, firstName, 1, 4), 'Alice');
  assert.equal(radioRiderName({ id: 2 }, firstName, 1, 4), 'Unknown');
});
