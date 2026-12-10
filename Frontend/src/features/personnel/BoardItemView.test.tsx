import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { StaffMember } from '@/api/admin.api';
import type { PersonnelItem } from '@/api/personnel.api';
import BoardItemView from './BoardItemView';

const card = (h: number) =>
    ({
        id: 'p1',
        kind: 'person',
        x: 0,
        y: 0,
        w: 160,
        h,
        z: 1,
        payload: { worker_id: 7 },
    }) as unknown as PersonnelItem;

const member = {
    id: 7,
    full_name: 'Бойко Олена Петрівна',
    specialization: 'solder',
    photo_version: null,
} as unknown as StaffMember;

const DOOR = 'Прохідна: прийшов 07:52, ще на заводі';

describe('BoardItemView: the door line on a person card («ХК-6»)', () => {
    it('draws the line under the mark on the full card', () => {
        render(
            <BoardItemView
                item={card(80)}
                member={member}
                rosterLoaded
                postLabel={() => 'Паяльщик'}
                door={DOOR}
            />,
        );
        expect(screen.getByText(DOOR)).toBeInTheDocument();
    });

    it('puts it in the small card’s title, where there is no room for a line', () => {
        const { container } = render(
            <BoardItemView
                item={card(40)}
                member={member}
                rosterLoaded
                postLabel={() => 'Паяльщик'}
                door={DOOR}
            />,
        );
        expect(screen.queryByText(DOOR)).not.toBeInTheDocument();
        expect(container.firstElementChild).toHaveAttribute('title', DOOR);
    });

    it('draws nothing when the door is not read', () => {
        render(
            <BoardItemView
                item={card(80)}
                member={member}
                rosterLoaded
                postLabel={() => 'Паяльщик'}
            />,
        );
        expect(screen.queryByText(/Прохідна/)).not.toBeInTheDocument();
    });
});
