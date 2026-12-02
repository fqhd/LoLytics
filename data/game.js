import fs from 'fs';

const CHAMPION_TO_INDEX = JSON.parse(
    fs.readFileSync('champion_to_index.json', 'utf8')
);

const EVENT_TYPES = [
    'CHAMPION_KILL',
    'BUILDING_KILL',
    'ELITE_MONSTER_KILL',
    'LEVEL_UP',
    'ITEM_PURCHASED',
    'ITEM_UNDO',
    'ITEM_DESTROYED',
    'ITEM_SOLD',
    'CHAMPION_TRANSFORM',
];
const EVENT_TYPE_TO_ID = Object.fromEntries(EVENT_TYPES.map((n, i) => [n, i]));

const BUILDING_TYPES = { TOWER_BUILDING: 0, INHIBITOR_BUILDING: 1 };
const LANE_TYPES     = { TOP_LANE: 0, MID_LANE: 1, BOT_LANE: 2 };
const TOWER_TYPES    = { NEXUS_TURRET: 0, BASE_TURRET: 1, INNER_TURRET: 2, OUTER_TURRET: 3 };
const NO_TOWER_TYPE  = 0xFF;
const MONSTER_TYPES  = { DRAGON: 0, RIFTHERALD: 1, HORDE: 2, BARON_NASHOR: 3 };
const MONSTER_SUB_TYPES = {
    EARTH_DRAGON: 0, AIR_DRAGON: 1, CHEMTECH_DRAGON: 2, HEXTECH_DRAGON: 3,
    FIRE_DRAGON: 4, WATER_DRAGON: 5, ELDER_DRAGON: 6,
};
const NO_MONSTER_SUB_TYPE = 0xFF;
const TRANSFORM_TYPES     = { ASSASSIN: 0, SLAYER: 1 };
const ITEM_EVENT_TYPES    = new Set(['ITEM_PURCHASED', 'ITEM_DESTROYED', 'ITEM_SOLD']);

const ASSIST_SLOTS = 10;

// -----------------------------------------------------------------
// Map bounds for Summoner's Rift (from HextechDocs)
// https://hextechdocs.dev/map-data/
// max: { x: 14870, y: 14980 }
// -----------------------------------------------------------------
const MAP_MAX_X = 14870;
const MAP_MAX_Y = 14980;

// Per-event byte sizes (no padding). C++ side must mirror this table.
export const EVENT_SIZES = {
    CHAMPION_KILL:      25,   // 5 hdr + 10 assists + 4 bounty + 1 killerId + 4 shutdownBounty + 1 victimId
    BUILDING_KILL:      10,   // 5 hdr + 5 × u8
    ELITE_MONSTER_KILL:  8,   // 5 hdr + 3 × u8
    LEVEL_UP:            7,   // 5 hdr + 2 × u8
    ITEM_PURCHASED:     10,   // 5 hdr + 4 itemId + 1 participantId
    ITEM_UNDO:          18,   // 5 hdr + 1 participantId + 4 goldGain + 4 beforeId + 4 afterId
    ITEM_DESTROYED:     10,   // same as ITEM_PURCHASED
    ITEM_SOLD:          10,   // same as ITEM_PURCHASED
    CHAMPION_TRANSFORM:  7,   // 5 hdr + 2 × u8
};

const SERIALIZABLE_TYPES = new Set(EVENT_TYPES);

function eventToBin(event) {
    const size = EVENT_SIZES[event.type];
    if (size == null) {
        throw new Error(`Unserializable event type: ${event.type}`);
    }

    const buf = Buffer.alloc(size, 0);
    buf.writeUInt8(EVENT_TYPE_TO_ID[event.type], 0);
    buf.writeInt32LE(event.timestamp | 0, 1);
    let off = 5;

    if (event.type === 'CHAMPION_KILL') {
        const assists = event.assistingParticipantIds || [];
        if (assists.length > ASSIST_SLOTS) {
            throw new Error(`Too many assists (${assists.length})`);
        }
        for (let i = 0; i < assists.length; i++) {
            buf.writeUInt8(assists[i], off + i);
        }
        off += ASSIST_SLOTS;
        buf.writeUInt32LE(event.bounty || 0, off); off += 4;
        buf.writeUInt8(event.killerId || 0, off); off += 1;
        buf.writeUInt32LE(event.shutdownBounty || 0, off); off += 4;
        buf.writeUInt8(event.victimId || 0, off); off += 1;
    }
    else if (event.type === 'LEVEL_UP') {
        buf.writeUInt8(event.level, off); off += 1;
        buf.writeUInt8(event.participantId, off); off += 1;
    }
    else if (ITEM_EVENT_TYPES.has(event.type)) {
        buf.writeUInt32LE(event.itemId, off); off += 4;
        buf.writeUInt8(event.participantId, off); off += 1;
    }
    else if (event.type === 'ITEM_UNDO') {
        buf.writeUInt8(event.participantId, off); off += 1;
        buf.writeInt32LE(event.goldGain | 0, off); off += 4;
        buf.writeUInt32LE(event.beforeId, off); off += 4;
        buf.writeUInt32LE(event.afterId, off); off += 4;
    }
    else if (event.type === 'BUILDING_KILL') {
        buf.writeUInt8(BUILDING_TYPES[event.buildingType], off); off += 1;
        buf.writeUInt8(LANE_TYPES[event.laneType], off); off += 1;
        buf.writeUInt8(event.teamId, off); off += 1;
        buf.writeUInt8(event.killerId, off); off += 1;
        buf.writeUInt8(
            event.towerType != null ? TOWER_TYPES[event.towerType] : NO_TOWER_TYPE,
            off,
        );
        off += 1;
    }
    else if (event.type === 'ELITE_MONSTER_KILL') {
        buf.writeUInt8(event.killerId, off); off += 1;
        buf.writeUInt8(MONSTER_TYPES[event.monsterType], off); off += 1;
        buf.writeUInt8(
            event.monsterSubType != null ? MONSTER_SUB_TYPES[event.monsterSubType]
                                         : NO_MONSTER_SUB_TYPE,
            off,
        );
        off += 1;
    }
    else if (event.type === 'CHAMPION_TRANSFORM') {
        buf.writeUInt8(event.participantId, off); off += 1;
        buf.writeUInt8(TRANSFORM_TYPES[event.transformType], off); off += 1;
    }

    if (off !== size) {
        throw new Error(
            `Event size mismatch for ${event.type}: wrote ${off}, expected ${size}`
        );
    }

    return buf;
}

// -----------------------------------------------------------------
// Scale a coordinate to a single unsigned byte (0–255)
// -----------------------------------------------------------------
function scaleToByte(value, maxValue) {
    const clamped = Math.max(0, Math.min(value, maxValue));
    return Math.round((clamped / maxValue) * 255);
}

// -----------------------------------------------------------------
// serializeGame now accepts a `positions` argument.
// `positions` must be an array of { x: number, y: number }
// in the same order as the `champions` array.
// The binary layout is:
//   [1 byte win]
//   [2 bytes per player: scaledX, scaledY]
//   [4 bytes events.length]
//   [ ...event data... ]
// -----------------------------------------------------------------
export function serializeGame(champions, win, events, positions) {
    const champBytes = Buffer.alloc(champions.length);
    for (let i = 0; i < champions.length; i++) {
        const idx = CHAMPION_TO_INDEX[champions[i]];
        if (idx == null) throw new Error(`Unknown champion: ${champions[i]}`);
        champBytes[i] = idx;
    }

    // Build the header:
    // 1 byte for win, then 2 bytes per player (x, y), then 4 bytes for event count
    const headerSize = 1 + champions.length * 2 + 4;
    const header = Buffer.alloc(headerSize, 0);
    header.writeUInt8(win ? 1 : 0, 0);
    let off = 1;

    for (let i = 0; i < champions.length; i++) {
        const pos = positions[i] || { x: 0, y: 0 }; // fallback to (0,0)
        header.writeUInt8(scaleToByte(pos.x, MAP_MAX_X), off); off += 1;
        header.writeUInt8(scaleToByte(pos.y, MAP_MAX_Y), off); off += 1;
    }

    header.writeUInt32LE(events.length, off);

    const parts = [champBytes, header];
    for (const ev of events) parts.push(eventToBin(ev));
    return Buffer.concat(parts);
}

export async function get_game_data(MATCH_ID, key) {
    try {
        let game = await fetch(
            `https://europe.api.riotgames.com/lol/match/v5/matches/${MATCH_ID}?api_key=${key}`
        );
        game = await game.json();

        const gameDate = new Date(game.info.gameEndTimestamp);
        const oneMonthAgo = new Date();
        oneMonthAgo.setMonth(oneMonthAgo.getMonth() - 1);
        if (gameDate < oneMonthAgo) return null;

        let timeline = await fetch(
            `https://europe.api.riotgames.com/lol/match/v5/matches/${MATCH_ID}/timeline?api_key=${key}`
        );
        timeline = await timeline.json();

        const champions = [];
        for (const participant of game.info.participants) {
            champions.push(participant.championName);
        }
        const win = game.info.participants[0].win;      // participant 0 is always blue

        // -----------------------------------------------------------------
        // Extract positions at minute 1 (frame index 1).
        // The timeline frames are at minute intervals.
        // frame[0] = minute 0, frame[1] = minute 1, etc.
        // -----------------------------------------------------------------
        const positions = [];
        const minute1Frame = timeline.info.frames[1]; // minute 1
        if (minute1Frame && minute1Frame.participantFrames) {
            // participantFrames is an object keyed by participant ID (1–10)
            // We need to align them with the `champions` array order.
            // The champion order comes from game.info.participants (1–10).
            for (const participant of game.info.participants) {
                const pid = participant.participantId; // 1–10
                const pFrame = minute1Frame.participantFrames[pid];
                if (pFrame && pFrame.position) {
                    positions.push({ x: pFrame.position.x, y: pFrame.position.y });
                } else {
                    positions.push({ x: 0, y: 0 }); // fallback if missing
                }
            }
        } else {
            // If minute 1 is missing, fill with zeros
            for (let i = 0; i < champions.length; i++) {
                positions.push({ x: 0, y: 0 });
            }
        }

        function is_strong_event(event) {
            if (event.type === 'ELITE_MONSTER_KILL' && event.killerId === 0) {
                return false;
            }
            return SERIALIZABLE_TYPES.has(event.type);
        }

        const events = [];
        for (const frame of timeline.info.frames) {
            for (const event of frame.events) {
                if (event.type === 'CHAMPION_KILL') {
                    try {
                        delete event.victimDamageDealt;
                        delete event.victimDamageReceived;
                        delete event.victimTeamfightDamageDealt;
                        delete event.victimTeamfightDamageReceived;
                    } catch (e) { /* noop */ }
                }
                if (is_strong_event(event)) events.push(event);
            }
        }

        const binary = serializeGame(champions, win, events, positions);

        return { binary, match: game };
    } catch (e) {
        return null;
    }
}