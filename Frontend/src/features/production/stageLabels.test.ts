import { describe, expect, it } from 'vitest';

import { EventStageSchema, StationKindSchema, UnitStageSchema } from '@/api/production.api';

import {
    EVENT_STAGE_LABELS,
    eventStageLabel,
    STATION_KIND_LABELS,
    stationKindLabel,
    UNIT_STAGE_LABELS,
    unitStageLabel,
} from './stageLabels';

describe('every production code has a word', () => {
    it.each(UnitStageSchema.options)('unit stage %s', (code) => {
        expect(UNIT_STAGE_LABELS[code]).toBeTruthy();
        expect(unitStageLabel(code)).not.toBe(code);
    });

    it.each(EventStageSchema.options)('event stage %s', (code) => {
        expect(EVENT_STAGE_LABELS[code]).toBeTruthy();
        expect(eventStageLabel(code)).not.toBe(code);
    });

    it.each(StationKindSchema.options)('station kind %s', (code) => {
        expect(STATION_KIND_LABELS[code]).toBeTruthy();
        expect(stationKindLabel(code)).not.toBe(code);
    });

    it('no list carries a word for a code the schema does not have', () => {
        expect(Object.keys(UNIT_STAGE_LABELS).sort()).toEqual([...UnitStageSchema.options].sort());
        expect(Object.keys(EVENT_STAGE_LABELS).sort()).toEqual(
            [...EventStageSchema.options].sort(),
        );
        expect(Object.keys(STATION_KIND_LABELS).sort()).toEqual(
            [...StationKindSchema.options].sort(),
        );
    });
});

describe('the words are the contract’s', () => {
    it('unit stages', () => {
        expect(UNIT_STAGE_LABELS).toEqual({
            printed: 'Надруковано',
            assembled: 'Зібрано',
            welded: 'Зварено',
            soldered: 'Спаяно',
            ready: 'Готово',
            packed: 'Упаковано',
            defect: 'Брак',
            scrapped: 'Списано',
            discarded: 'Викинуто',
        });
    });

    it('event stages', () => {
        expect(EVENT_STAGE_LABELS).toEqual({
            assembled: 'Зібрано',
            welded: 'Зварено',
            soldered: 'Спаяно',
            tested_ok: 'ВТК: готово',
            tested_defect: 'ВТК: брак',
            reprint: 'Передрук',
            packed: 'Упаковано',
        });
    });

    it('station kinds', () => {
        expect(STATION_KIND_LABELS).toEqual({
            assembly: 'Збірка',
            welding: 'Зварювання',
            soldering: 'Паяння',
            testing: 'ВТК',
            packing: 'Пакування',
        });
    });
});

describe('codes this build has not heard of', () => {
    it('come back as themselves rather than as an empty cell', () => {
        // Not `packed` / `packing` any more: «ЗВ-3» gave them words.
        expect(unitStageLabel('shipped')).toBe('shipped');
        expect(eventStageLabel('shipped')).toBe('shipped');
        expect(stationKindLabel('painting')).toBe('painting');
    });

    it('are not confused with properties every object has', () => {
        expect(unitStageLabel('toString')).toBe('toString');
    });

    it('a table that scans no stage has no kind word', () => {
        expect(stationKindLabel(null)).toBeNull();
        expect(stationKindLabel(undefined)).toBeNull();
    });
});
