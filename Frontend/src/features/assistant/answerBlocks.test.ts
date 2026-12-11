import { describe, expect, it } from 'vitest';

import { answersMessage, asksOf, NO_CLARIFYING, parseAnswer } from './answerBlocks';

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

describe('clarifying questions («ПМ-2b», P-195.3)', () => {
    it('reads «Питання» with its «Варіанти» line, numbered or bulleted, bold or plain', () => {
        const blocks = parseAnswer(
            [
                'Уточню.',
                '1. Питання: Який струм розряду?',
                'Варіанти: 10 А | 20 А |  | 30 А',
                '',
                '- **Питання:** Яка температура?**',
                '- Варіанти: до 25 °C | до 40 °C',
                'Питання: Корпус потрібен?',
            ].join('\n'),
        );
        expect(blocks).toEqual([
            { kind: 'paragraph', lines: ['Уточню.'] },
            { kind: 'ask', question: 'Який струм розряду?', options: ['10 А', '20 А', '30 А'] },
            { kind: 'ask', question: 'Яка температура?', options: ['до 25 °C', 'до 40 °C'] },
            { kind: 'ask', question: 'Корпус потрібен?', options: [] },
        ]);
        expect(asksOf(blocks)).toHaveLength(3);
    });

    it('keeps a «Варіанти» line that follows no question as text', () => {
        expect(parseAnswer('Є два шляхи.\nВаріанти: a | b')).toEqual([
            { kind: 'paragraph', lines: ['Є два шляхи.', 'Варіанти: a | b'] },
        ]);
    });

    it("writes the answers message in the design's words", () => {
        const asks = asksOf(parseAnswer('Питання: Струм?\nПитання: Корпус?'));
        expect(answersMessage(asks, ['20 А', undefined])).toBe(
            'Відповіді на уточнення:\n1. Струм? 20 А\n2. Корпус? не важливо',
        );
        expect(NO_CLARIFYING).toBe('Відповідайте без уточнень.');
    });
});
