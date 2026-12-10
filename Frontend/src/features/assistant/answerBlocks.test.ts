import { describe, expect, it } from 'vitest';

import { parseAnswer } from './answerBlocks';

describe('parseAnswer («ПМ-1a» D3, D10)', () => {
    it('cuts paragraphs at blank lines and gathers numbered steps', () => {
        expect(
            parseAnswer(
                'Відкрийте склад.\n\n1. Натисніть «Прихід».\n2) Оберіть матеріал.\nГотово.',
            ),
        ).toEqual([
            { kind: 'paragraph', lines: ['Відкрийте склад.'] },
            { kind: 'steps', items: ['Натисніть «Прихід».', 'Оберіть матеріал.'] },
            { kind: 'paragraph', lines: ['Готово.'] },
        ]);
    });

    it('turns a «Відкрити» line with a known route into a button', () => {
        expect(parseAnswer('Залишки тут.\nВідкрити: warehouse/stock')).toEqual([
            { kind: 'paragraph', lines: ['Залишки тут.'] },
            {
                kind: 'open',
                route: 'warehouse/stock',
                path: '/panel/warehouse/stock',
                label: 'Склад › Залишки',
            },
        ]);
    });

    it('refuses a target the map does not know: the line stays text', () => {
        for (const line of [
            'Відкрити: warehouse/secret',
            'Відкрити: https://example.org/login',
            'Відкрити: ../../admin',
        ]) {
            expect(parseAnswer(line)).toEqual([{ kind: 'paragraph', lines: [line] }]);
        }
    });

    it('keeps markup as characters: nothing in an answer is HTML', () => {
        const blocks = parseAnswer('<img src=x onerror=alert(1)> **жирний**');
        expect(blocks).toEqual([
            { kind: 'paragraph', lines: ['<img src=x onerror=alert(1)> **жирний**'] },
        ]);
    });
});
