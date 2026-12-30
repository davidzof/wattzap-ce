/**
 * Wattzap 3D DS race radio — issue #132.
 * "Le Patron": concise, slightly excitable Franglais tactical advice.
 * Reads race state only; it never changes power, physics or AI decisions.
 *
 * HOW IT FITS INTO WATTZAP
 * -------------------------
 * 1. index.html creates one radio via createRaceRadio(...).
 * 2. At the start of a race it calls start({ race, total, rank }).
 * 3. During the race it calls update({ race, total, rank, step, ... }).
 * 4. The application's animation loop calls tick() to expire the display.
 * 5. At the finish it calls finish(rank, riderCount).
 *
 * The radio reads the existing AI event log and current rider positions. It
 * does NOT create events, change rider effort, or affect the race outcome.
 * Messages are deliberately short and use some French/Italian cycling jargon.
 *
 * UNIT CONVENTIONS
 * ----------------
 * Rider x, race total and gaps: metres along the route (not GPS coordinates).
 * Race step and cooldowns: seconds. The optional now() clock is also seconds.
 * Riders[0]: human rider (current race-engine convention).
 *
 * All tactical groupings below are approximate and local to the radio. They
 * must not be confused with the engine's actual cooperative-pursuit groups.
 */
// A gap larger than this starts a separate *radio* group. This value is not
// used by the race engine and changing it only changes what the DS says.
const GROUP_GAP = 35; // metres between consecutive riders

// Minimum interval between displayed announcements, by urgency (race seconds).
// A higher-priority announcement can sometimes interrupt earlier commentary.
const COOLDOWN = {
    critical: 5,
    high: 9,
    medium: 16,
    low: 25
};
// Numeric values make it easy to order candidates (highest priority first).
const PRIORITY = {
    low: 1,
    medium: 2,
    high: 3,
    critical: 4
};

/** Format a race position as 1st, 2nd, 3rd, etc., including 11th–13th. */
function ordinal(n) {
    const suffix = n % 100 >= 11 && n % 100 <= 13 ? 'th' :
        n % 10 === 1 ? 'st' : n % 10 === 2 ? 'nd' : n % 10 === 3 ? 'rd' : 'th';
    return `${n}${suffix}`;
}

/**
 * Build groups from physical distance along the road.
 *
 * We sort riders from furthest ahead to furthest behind. A rider belongs to
 * the last group if the gap to its rearmost rider is <= GROUP_GAP. Thus a
 * compact line of riders can count as one group even if its total length is
 * greater than GROUP_GAP.
 *
 * Each group records its front and back positions and its ordered riders.
 * This function does not reorder or modify the original race.riders array.
 */
function groupsFor(riders) {
    const ordered = riders.filter(r => Number.isFinite(r?.x)).slice().sort((a, b) => b.x - a.x);
    const groups = [];
    for (const rider of ordered) {
        const group = groups.at(-1);
        if (!group || group.back - rider.x > GROUP_GAP) groups.push({
            front: rider.x,
            back: rider.x,
            riders: [rider]
        });
        else {
            group.back = rider.x;
            group.riders.push(rider);
        }
    }
    return groups;
}

/**
 * Describe where the human is relative to nearby riders and groups.
 *
 * - current: the group containing the human, or a one-person group if solo
 * - ahead / behind: neighbouring groups (not necessarily the main peloton)
 * - main: the largest group with at least two riders
 * - behindMain: human is in a separate group behind the main group
 * - between: human is isolated between two groups with >=2 riders each
 * - atBack / atFront: position within the human's own group
 *
 * These are inferred from geometry at this moment, not from an explicit
 * peloton-membership field in the race engine. Null means no valid human
 * position is available yet.
 */
export function radioSituation(race) {
    const human = race?.riders?.[0];
    if (!human || !Number.isFinite(human.x)) return null;
    const groups = groupsFor(race.riders);
    const current = groups.find(g => g.riders.includes(human));
    if (!current) return null;
    const index = groups.indexOf(current);
    const ahead = index > 0 ? groups[index - 1] : null;
    const behind = index + 1 < groups.length ? groups[index + 1] : null;
    // Positive empty-road gaps, measured between the nearest ends of groups.
    const gapAhead = ahead ? Math.max(0, ahead.back - current.front) : Infinity;
    const gapBehind = behind ? Math.max(0, current.back - behind.front) : Infinity;
    // Largest multi-rider group is our best approximation of the peloton.
    const main = groups.filter(g => g.riders.length >= 2).sort((a, b) => b.riders.length - a.riders.length)[0] || null;
    const behindMain = main && main !== current && main.back > current.front;
    const isolated = current.riders.length === 1;
    // "Chasse patate": solo rider with a sizeable gap both forwards and back.
    const between = isolated && ahead?.riders.length >= 2 && behind?.riders.length >= 2 && gapAhead > GROUP_GAP && gapBehind > GROUP_GAP;
    const inGroup = current.riders.length > 1;
    // Position by ORDER within the group, not distance from its ends: in a
    // compact bunch the front rider can be within 12 m of the rear rider.
    // Require at least three riders before calling anyone the group's rear.
    const groupPosition = current.riders.indexOf(human); // 0 is the front rider
    const groupSize = current.riders.length;
    const atBack = groupSize >= 3 && groupPosition >= Math.floor(groupSize * 2 / 3);
    const atFront = inGroup && groupPosition < Math.ceil(groupSize / 3);
    return {
        human,
        groups,
        current,
        ahead,
        behind,
        main,
        behindMain: !!behindMain,
        isolated,
        between: !!between,
        inGroup,
        atBack,
        atFront,
        gapAhead,
        gapBehind
    };
}

/**
 * Translate AI *strategies* into vocabulary the DS can use.
 * These are descriptions of the existing behaviour, not new rider abilities.
 * For example, "finisseur" here means an opportunistic attacker; we do not
 * assume special climbing or team-support skills.
 */
function styleOf(rider) {
    switch (rider?.strategy) {
        case 'opportunist':
            return 'finisseur';
        case 'chaser':
            return 'chasseur';
        case 'steady':
            return 'passista';
        case 'passive':
            return 'wheelsucker';
        default:
            return null;
    }
}

/**
 * Occasionally use the full rider name for more natural DS commentary.
 * Stable pseudo-random choice per race seed and event: a replay says the same
 * thing, without using Math.random() or mutating any race data.
 */
export function radioRiderName(rider, firstName, seed, eventIndex, eventType = '') {
    const shortName = firstName(rider);
    const fullName = typeof rider?.name === 'string' ? rider.name.trim() : '';
    if (!fullName || !/\s/.test(fullName) || fullName === shortName) return shortName;

    // FNV-1a-style 32-bit hash of stable event data. About one third of
    // eligible mentions use a full name. No Math.random(), so race replays and
    // automated tests get the same dialogue every time.
    const key = `${seed ?? 0}:${eventIndex}:${rider.id ?? ''}:${eventType}`;
    let hash = 2166136261;
    for (let i = 0; i < key.length; i++) {
        hash = Math.imul(hash ^ key.charCodeAt(i), 16777619) >>> 0;
    }
    return hash % 100 < 33 ? fullName : shortName;
}

/**
 * Create a radio controller for the two display elements in index.html.
 *
 * element: wrapper whose `hidden` and `active` CSS class control visibility
 * textElement: child into which the current announcement is written
 * firstName(rider): application callback for a rider's short display name
 * now(): wall-clock seconds, injectable to test display expiry without delays
 *
 * Public API: { reset, start, update, finish, tick }.
 * Call update with the current simulation step; call tick from the view loop.
 */
export function createRaceRadio({
    element,
    textElement,
    firstName,
    now = () => performance.now() / 1000
}) {
    if (!element || !textElement) throw new Error('DS radio requires its display elements');
    if (typeof firstName !== 'function') throw new Error('DS radio requires a rider name resolver');

    // Private state for this particular race radio (no globals shared by races).
    // eventCursor prevents rereading old events on every simulation update.
    let eventCursor = 0;
    // Simulation time, accumulated from update(step). Controls radio cooldowns.
    let clock = 0;
    // The most recent *displayed* message, including its urgency.
    let lastShownAt = -Infinity;
    let lastPriority = 0;
    // Per-topic cooldowns: prevent repeated "attack" or "move up" messages
    // even when separate events meet the same conditions.
    let lastCategory = new Map();
    // Previous frame's context; used to detect changes rather than constantly
    // announce the rider's current rank or whether they are at the back.
    let lastRank = 0;
    let lastDistance = Infinity;
    let lastSituation = null;
    // Display expiry uses wall-clock seconds, not simulation seconds: the
    // message remains readable if the race is paused or the frame rate varies.
    let hideAt = 0;
    let final = false;

    /** Immediately hide the radio, used when resetting or starting a race. */
    function hide() {
        element.classList.remove('active');
        element.hidden = true;
        hideAt = 0;
    }

    /** Show a message and schedule its CSS fade-out (duration in seconds). */
    function show(message, duration = 7) {
        textElement.textContent = message;
        element.hidden = false;
        element.classList.add('active');
        hideAt = now() + duration;
    }

    /** Clear all state so a new race cannot inherit old events or cooldowns. */
    function reset() {
        eventCursor = 0;
        clock = 0;
        lastShownAt = -Infinity;
        lastPriority = 0;
        lastCategory = new Map();
        lastRank = 0;
        lastDistance = Infinity;
        lastSituation = null;
        final = false;
        hide();
    }

    /** Establish the initial position without announcing an artificial change. */
    function start({
        race,
        total,
        rank
    }) {
        reset();
        if (!race?.riders?.[0]) return;
        lastDistance = Math.max(0, total - race.riders[0].x);
        lastRank = rank;
        lastSituation = radioSituation(race);
    }

    /**
     * Evaluate a race snapshot and possibly announce ONE tactical message.
     *
     * This is the radio's main decision function. It never writes to the race:
     * it reads new engine events, checks the rider's current situation, creates
     * candidate messages, then selects the most urgent eligible one.
     *
     * NOTE: The radio uses two clocks:
     * - `step` advances `clock` for race-time cooldowns and message triggers.
     * - `now()` in show()/tick() handles how long text remains on screen.
     *
     * Updates are silent when paused, finished, or after finish() has been sent.
     */
    function update({
        race,
        total,
        rank,
        step,
        paused = false,
        finished = false
    }) {
        if (!race?.riders?.[0] || paused || finished || final) return;
        clock += Number.isFinite(step) && step > 0 ? step : 0;
        const t = clock;
        const s = radioSituation(race);
        if (!s) return;
        // Possible messages compete for one on-screen slot. `offer` also filters
        // out recently announced categories. `repeat` is a category-specific
        // cooldown in race seconds; Infinity means "only once this race".
        const candidates = [];
        const offer = (category, text, priority = 'medium', repeat = 75) => {
            if (!text || t - (lastCategory.get(category) ?? -Infinity) < repeat) return;
            candidates.push({
                category,
                text,
                priority: PRIORITY[priority],
                priorityName: priority
            });
        };
        const remaining = Math.max(0, total - s.human.x);

        // Announce remaining-distance milestones only when we *cross* them. The
        // special 1 km message corresponds to the cycling "flamme rouge".
        for (const km of [20, 10, 5, 4, 3, 2, 1]) {
            const marker = km * 1000;
            if (total >= marker - 50 && lastDistance > marker && remaining <= marker) {
                if (km === 1) offer(`km-${km}`, 'Flamme rouge! One kilometre. Faut être placé!', 'critical', Infinity);
                else if (km <= 3) offer(`km-${km}`, `${km} km to go. Stay in the wheels. Ça va frotter!`, 'high', Infinity);
                else offer(`km-${km}`, `${km} km to go. Eyes forward, smooth power.`, 'medium', Infinity);
            }
        }
        lastDistance = remaining;

        // Consume each event once, using `eventCursor` as a read pointer. The
        // engine logs rider IDs, not indexes into the riders array. We use the
        // rider's *current* position when deciding relevance; if processing a
        // backlog, that position may differ from where the event happened.
        const newEvents = race.events || [];
        for (; eventCursor < newEvents.length; eventCursor++) {
            const e = newEvents[eventCursor];
            if (!e || e.rider === 0) continue;
            const rider = e.rider == null ? null : race.riders.find(r => r.id === e.rider);
            // Global tempo announcements are interpreted according to where YOU
            // are: easing pace is a recovery opportunity inside the bunch, but a
            // chance to catch up if you are dropped behind it.
            if (e.type === 'peloton tempo') {
                if (e.detail === 'relaxed') {
                    if (s.behindMain || (s.ahead && s.isolated))
                        offer('tempo-relaxed-chase', 'Voilà! The bunch is easing. Allez, remonte! Close that gap!', 'high', 65);
                    else if (s.inGroup) offer('tempo-relaxed-group', 'Bon, tranquille. The pace has eased. Stay in the wheels.', 'low', 105);
                    else if (!s.ahead) offer('tempo-relaxed-front', 'The bunch has eased behind. Keep your advantage!', 'low', 90);
                } else if (e.detail === 'racing') {
                    if (s.behindMain) offer('tempo-racing-behind', 'Attention, ça va casser! The bunch is riding away!', 'high', 65);
                    else offer('tempo-racing', 'Ça accélère! Stay on the wheels, lâche rien!', 'medium', 80);
                } else if (e.detail === 'normal') {
                    if (s.behindMain) offer('tempo-normal-behind', 'The bunch is riding tempo. Ride smooth, close the gap.', 'low', 100);
                    else offer('tempo-normal', 'Fais le tempo. The pace is steady again.', 'low', 110);
                }
                continue;
            }
            if (!rider || !Number.isFinite(rider.x)) continue;
            // Signed road gap: positive means the other rider is AHEAD of you.
            // Ignore far-away actions to avoid narrating the whole field.
            const gap = rider.x - s.human.x;
            const absGap = Math.abs(gap);
            const name = radioRiderName(rider, firstName, race.seed, eventCursor, e.type);
            const type = styleOf(rider);
            // Events from Racing 0.9.3: attacks and bridges are most valuable if
            // close enough to affect the human rider. Catches and cooperation are
            // reported sparingly using their own announcement categories.
            if (e.type === 'attacking' || e.type === 'counterattacking' || e.type === 'bridging') {
                if (absGap > 140) continue;
                // Attacks behind the rider aren't urgent. Don't panic about riders
                // who are already well behind, unless they're bridging towards us.
                if (gap < -45 && e.type !== 'bridging') continue;
                if (e.type === 'bridging') {
                    offer(`bridge-${rider.id}`, `${name} is bridging! Keep an eye on that move.`, 'medium', 90);
                } else {
                    const detail = type === 'finisseur' ? ' That finisseur is dangerous!' : '';
                    offer(`attack-${rider.id}`, `Attention! ${name} is attacking! Il faut sauter dedans!${detail}`, gap >= -10 ? 'high' : 'medium', 85);
                }
            } else if (e.type === 'breakaway established') {
                if (gap > 5 && gap < 200) offer(`break-${rider.id}`, `${name} has a gap! Don't let that move go!`, 'high', 100);
            } else if (e.type === 'catch' || e.type === 'caught' || e.type === 'wheel reached') {
                if (absGap < 85) offer(`catch-${rider.id}`, `${name} is back in contact. Stay sharp!`, 'medium', 95);
            } else if (e.type === 'cooperating') {
                if (absGap < 100) offer('cooperation', "They're working together. Roll through, smooth turns!", 'medium', 100);
            } else if (e.type === 'refusing') {
                if (absGap < 100) offer('refusing', `${name} won't pull. Ne passe plus! Save your legs.`, 'medium', 100);
            }
        }

        // Situation-based advice complements discrete engine events. The DS never
        // invents crosswinds, crashes or team orders. The if/else chain prevents
        // contradictory position instructions in the same update.
        if (s.between) {
            // A simple distance heuristic, not a physiological prediction: suggest
            // bridging a small gap, or waiting for help when the gap is larger.
            const canBridge = s.gapAhead <= 70;
            offer('chasse-patate', canBridge ?
                'Chasse patate! One good effort and you can bridge across. Allez!' :
                'Chasse patate! Long way across. Don\'t burn everything — wait for help.', 'high', 100);
        } else if (s.behindMain && s.gapAhead > 35 && s.gapAhead < 115 &&
            lastSituation && lastSituation.gapAhead < s.gapAhead - 15) {
            offer('elastic', "The elastic is snapping! Lâche rien, get back on that wheel!", 'high', 85);
        } else if (rank > 1 && s.inGroup && s.atBack && !lastSituation?.atBack && remaining > 1000) {
            offer('move-up', 'Remonte! Remonte! Faut être placé!', 'medium', 130);
        } else if (s.inGroup && s.atFront && !lastSituation?.atFront && remaining > 1000) {
            offer('in-wheels', 'Mets-toi dans les roues! Stay out of the wind.', 'low', 135);
        }

        // Mention small rank changes, but avoid nagging about large reshuffles
        // or telling a rider already detached from the bunch to sit in wheels.
        if (lastRank && rank !== lastRank && Math.abs(rank - lastRank) <= 2 && remaining > 1000) {
            if (rank < lastRank) offer('rank-up', `You're up to ${ordinal(rank)}. Bien joué!`, 'low', 75);
            else if (!s.behindMain) offer('rank-down', `You're ${ordinal(rank)}. Stay in the wheels.`, 'low', 85);
        }
        lastRank = rank;
        lastSituation = s;

        // One-time urgency near the finish; these should take precedence over
        // routine tempo changes or rider-type commentary.
        if (remaining < 700 && s.inGroup && s.current.riders.length >= 3)
            offer('sprint-tension', 'Ça va frotter! Stay up front. C’est maintenant que ça se joue!', 'high', Infinity);
        if (remaining < 180)
            offer('final-drive', 'Allez mon gars! FULL GAS! LÂCHE RIEN!', 'critical', Infinity);

        // Highest priority first. A message can go out after its normal cooldown,
        // or after 3 seconds if it is MORE urgent than the last announcement.
        // The chosen category is stamped only when actually shown, not offered;
        // discarded candidates remain eligible on a later update.
        candidates.sort((a, b) => b.priority - a.priority);
        const selected = candidates.find(c => {
            const wait = COOLDOWN[c.priorityName];
            const elapsed = t - lastShownAt;
            return elapsed >= wait || (c.priority > lastPriority && elapsed >= 3);
        });
        if (selected) {
            lastCategory.set(selected.category, t);
            lastShownAt = t;
            lastPriority = selected.priority;
            show(selected.text, selected.priority >= PRIORITY.high ? 7.5 : 6.5);
        }
    }

    /** Final result overrides normal commentary and ends tactical updates. */
    function finish(rank, riderCount) {
        final = true;
        show(`Finish! ${ordinal(rank)} of ${riderCount}. Bien joué, allez!`, 10);
    }

    /**
     * Expire a displayed message without directly hiding the element. CSS uses
     * the removed `active` class to animate a fade-out; `show` can re-activate
     * the same element on the next announcement.
     */
    function tick() {
        if (hideAt && now() > hideAt) {
            element.classList.remove('active');
            hideAt = 0; // CSS handles the fade out, as before.
        }
    }

    reset();
    return {
        reset,
        start,
        update,
        finish,
        tick
    };
}