import { describe, expect, it } from 'vitest';

import {
    answerFor,
    answerLabel,
    currentGroup,
    groupKey,
    groupsOf,
    postsIn,
    type PickGroup,
} from './traineePick';

const WELDERS: PickGroup = { code: 'welder', label: 'Зварники', default_code: 'welder' };
const LOOSE: PickGroup = { code: null, label: 'Інші посади', default_code: null };
const CHOICES = [
    { code: 'welder', label: 'Зварник', group_code: 'welder', is_group_default: true },
    { code: 'spot_welder', label: 'Точковий зварник', group_code: 'welder' },
    { code: 'packer', label: 'Пакувальник', group_code: null },
];

describe('traineePick («Р-20»)', () => {
    it('reads an offer from before the groups as one unnamed bucket', () => {
        const groups = groupsOf({ choices: [{ code: 'packer', label: 'Пакувальник' }] });

        expect(groups).toEqual([{ code: null, label: '', default_code: null }]);
        // The only group is the current one without a press.
        expect(currentGroup(groups, null)).toBe(groups[0]);
    });

    it('asks nothing when nothing is on offer', () => {
        expect(groupsOf({ choices: [] })).toEqual([]);
    });

    it('never gives the unnamed bucket the placeholder value', () => {
        expect(groupKey(LOOSE)).toBe('-');
        expect(groupKey(WELDERS)).toBe('welder');
    });

    it('waits for a press when there are several groups', () => {
        expect(currentGroup([WELDERS, LOOSE], null)).toBeNull();
        expect(currentGroup([WELDERS, LOOSE], '-')).toBe(LOOSE);
    });

    it('puts every post in the group it names', () => {
        expect(postsIn(CHOICES, WELDERS).map((c) => c.code)).toEqual(['welder', 'spot_welder']);
        expect(postsIn(CHOICES, LOOSE).map((c) => c.code)).toEqual(['packer']);
    });

    it('turns the two picks into what goes on the wire', () => {
        expect(answerFor(null, null)).toBeNull();
        expect(answerFor(WELDERS, null)).toEqual({ chosenGroup: 'welder' });
        expect(answerFor(WELDERS, 'spot_welder')).toEqual({
            chosenSpec: 'spot_welder',
            chosenGroup: 'welder',
        });
        // No group code means no default to fall back to.
        expect(answerFor(LOOSE, null)).toBeNull();
        expect(answerFor(LOOSE, 'packer')).toEqual({ chosenSpec: 'packer' });
        expect(answerFor({ ...WELDERS, default_code: null }, null)).toBeNull();
    });

    it('names the post a group-only answer ends on', () => {
        expect(answerLabel(CHOICES, { chosenGroup: 'welder' }, WELDERS)).toBe('Зварник');
        expect(answerLabel(CHOICES, { chosenSpec: 'packer' }, LOOSE)).toBe('Пакувальник');
    });
});
