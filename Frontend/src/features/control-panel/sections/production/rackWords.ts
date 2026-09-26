import type { RackStage } from '@/api/production.api';

/**
 * A rack named by what its packs wait for («П-2»). Racks carry no code
 * («О-3»), and the flow is one way, so the stage a pack stands at says which
 * rack it is on — and «чекає на паяння» is what a brigadier walks to.
 */
export const RACK_WAITS_FOR: Record<RackStage, string> = {
    assembled: 'чекає на зварювання',
    welded: 'чекає на паяння',
    soldered: 'чекає на ВТК',
};
