import { z } from 'zod';

import { CatalogMediaSchema, UploadResultSchema } from '@/api/catalog.api';
import { API_BASE_URL, ApiError, api } from '@/api/client';
import {
    DayRateSchema,
    PayDaySchema,
    PayStateSchema,
    WorkerRequestSchema,
} from '@/api/payments.schema';
import { BatteryLabelKindSchema, type BatteryLabelKind } from '@/api/staff.api';
import { validate, validateList, validateStrict } from '@/api/validate';
import { BatteryColorSchema } from '@/lib/batteryColor';
import { employmentFilePart, orderedFilters, type EmploymentFilter } from '@/lib/employment';

// The two rows the worker's phone reads as well. Defined in their own module
// and re-exported here so the existing imports keep working — see that file
// for why the cabinet may not import this one.
export { PayDaySchema, WorkerRequestSchema };
export type { PayDay, WorkerRequest } from '@/api/payments.schema';

// ==========================================
// ZOD SCHEMAS
// ==========================================
// Everything the director's dashboard renders used to be typed `any[]`, so a
// renamed backend field showed up as a blank cell rather than an error. The
// schemas below give the components real types and report drift at runtime —
// see api/validate.ts for why they report instead of throwing.

/** «Списання за скануванням» — the warehouse's one switch («У-7»). */
export const WarehouseSettingsSchema = z.object({
    auto_spend_by_scan: z.boolean(),
});
export type WarehouseSettings = z.infer<typeof WarehouseSettingsSchema>;

/**
 * One day of «Списано за сканами» («У-7»): the packs whose assembly scan took
 * components off the shelf, and what they took, already worded («44,4»).
 */
export const ScanWriteOffDaySchema = z.object({
    day: z.string(),
    packs: z.number().int(),
    materials: z.array(z.object({ name: z.string(), unit: z.string(), amount: z.string() })),
});
export type ScanWriteOffDay = z.infer<typeof ScanWriteOffDaySchema>;

/** An order in work as the warehouse's «До замовлення» picker reads it («У-6»). */
export const ArrivalOrderSchema = z.object({
    id: z.number().int(),
    customer: z.string(),
    due_date: z.string().nullable(),
    /** Material id (as a string key) → what this order is still short of. */
    short: z.record(z.string(), z.number()),
});
export type ArrivalOrder = z.infer<typeof ArrivalOrderSchema>;

export const MaterialSchema = z.object({
    id: z.number(),
    name: z.string(),
    current_stock: z.number(),
    unit: z.string(),
    // What kind of part this is — a `material_kinds.code`, never the Ukrainian
    // label beside it. The battery card's components picker groups one flat run
    // of names into `<optgroup>`s by this column, which is why the dictionary
    // exists at all. `null` is a real answer meaning «вид не вказано»: every
    // material the plant already holds predates the dictionary, and there is
    // deliberately no «інше» row for them to be swept into.
    kind: z.string().nullable(),
    // Optional here and on the two schemas below, unlike every other new field.
    // The block is written by «Ж-2», which ships on its own track, and the
    // cheapest way for a card list assembled before it — a test fixture, a
    // cached answer from a backend still on the previous image — to keep
    // parsing is for its absence to be legal. What it is NOT is nullable: the
    // server answers three nulls rather than omitting the key, so a screen has
    // one way to ask «is there a photograph» instead of two.
    media: CatalogMediaSchema.optional(),
    // What each warehouse holds of it («Ж-4a»); `current_stock` stays the sum.
    // Only warehouses that ever held it are listed — a missing one is 0.
    // Optional for the same reason as `media`: fixtures and a cached answer
    // from the previous image still parse.
    stocks: z.array(z.object({ warehouse_id: z.number(), quantity: z.number() })).optional(),
});
export type Material = z.infer<typeof MaterialSchema>;

/**
 * What «Заповнити з сайту» reads off a product page («Ж-4d»).
 *
 * Every field is a string, empty when the page had none — never null, so the
 * form has one way to ask «is there a description». `image_preview` is the
 * photo as a `data:` URL made on our server: the panel's CSP admits no image
 * from the shop's own host, and a picture that does not decode arrives as an
 * empty preview with `image_note` saying why. `image_url` is what to keep, and
 * is empty exactly when there is no preview.
 */
export const MaterialPageInfoSchema = z.object({
    title: z.string(),
    description: z.string(),
    image_url: z.string(),
    image_preview: z.string(),
    image_note: z.string(),
    source: z.string(),
});
export type MaterialPageInfo = z.infer<typeof MaterialPageInfoSchema>;

/**
 * The wait for a page and its photo: the server gives each fetch ten seconds
 * and does the two one after the other, so the house twenty would give up on
 * a slow shop the server was still reading.
 */
const SITE_FETCH_TIMEOUT_MS = 30_000;

/** A place the stock lies in («Ж-4a»). Never deleted — switched off at most. */
export const WarehouseSchema = z.object({
    id: z.number(),
    name: z.string(),
    is_default: z.boolean(),
    is_active: z.boolean(),
    keeper_worker_id: z.number().nullable(),
    keeper_name: z.string().nullable(),
    created_at: z.string().nullable(),
});
export type Warehouse = z.infer<typeof WarehouseSchema>;

/** A person an issue or a return may name, with what orders them on a list. */
export const WarehousePersonSchema = z.object({
    id: z.number(),
    full_name: z.string(),
    spec_order: z.number().nullable(),
});
export type WarehousePerson = z.infer<typeof WarehousePersonSchema>;

const PlaceSchema = z.object({ id: z.number(), name: z.string() });

/**
 * One line of «Рухи». `amount` is signed (− left the shelf); a transfer leg
 * names both ends, the other one null if its row is gone.
 */
export const WarehouseMoveSchema = z.object({
    id: z.number(),
    at: z.string().nullable(),
    tx_type: z.string(),
    type_label: z.string(),
    material: z.object({
        id: z.number().nullable(),
        name: z.string(),
        unit: z.string(),
        media: CatalogMediaSchema.optional(),
    }),
    amount: z.number(),
    warehouse: PlaceSchema,
    transfer: z.object({ from: PlaceSchema.nullable(), to: PlaceSchema.nullable() }).nullable(),
    actor: z.object({ id: z.number().nullable(), name: z.string() }),
    counterparty: z.object({ id: z.number().nullable(), name: z.string() }).nullable(),
    comment: z.string().nullable(),
    order_id: z.number().nullable(),
    unit_serial: z.string().nullable(),
});
export type WarehouseMove = z.infer<typeof WarehouseMoveSchema>;

const WarehouseHistorySchema = z.object({
    date_from: z.string(),
    date_to: z.string(),
    total: z.number(),
    limit: z.number(),
    rows: z.array(z.unknown()),
});

/** What «Рухи» shows: the period the server applied, the count, the page. */
export interface WarehouseHistory {
    dateFrom: string;
    dateTo: string;
    total: number;
    rows: WarehouseMove[];
}

/** The three movements a person records on one warehouse («Ж-4a»). */
export type StockMovement = 'IN' | 'OUT' | 'RETURN';

// One line of a bill of material. Keyed by the card («Ж-4e»); `battery_name`
// is the card's name as it reads now, for display only.
export const BatterySpecSchema = z.object({
    id: z.number(),
    battery_id: z.number(),
    battery_name: z.string(),
    material_name: z.string(),
    unit: z.string(),
    quantity_per_unit: z.number(),
});
export type BatterySpec = z.infer<typeof BatterySpecSchema>;

/** One «підпис: значення» line of the big label, in the order it prints. */
export const BatteryLabelLineSchema = z.object({
    label: z.string(),
    value: z.string(),
});
export type BatteryLabelLine = z.infer<typeof BatteryLabelLineSchema>;

/**
 * A narrower internal face the card may print its article in («Ж-1f»). Mirrors
 * `label_render.TITLE_FONTS` and `ck_battery_configs_label_title_font`.
 */
export const TitleFontSchema = z.enum(['B', 'C']);
export type TitleFont = z.infer<typeof TitleFontSchema>;

export const BatteryConfigSchema = z.object({
    id: z.number(),
    name: z.string(),
    // «Ж-1e»: whether the name is spelled by the scheme and is what the parts
    // spell — «За схемою» on the card, otherwise «Не за схемою — дозволено».
    // Optional for a reply from before the field.
    by_scheme: z.boolean().optional(),
    norm: z.number(),
    // The welding norm beside the soldering one, and deliberately NOT defaulted
    // to 1: `norm` reads 1 on all twelve live cards because that is what the
    // form shipped with, not because anybody timed a shift. null is «не задана»
    // and the card says those words instead of a number nobody stands behind.
    norm_weld: z.number().nullable(),
    // No assembly or testing norm («У-5b», 13.11.2026): only welding and
    // soldering have one. A reply from an older server that still carries
    // `norm_assemble` / `norm_test` parses — z.object drops unknown keys.
    // The number alone. Until 04.09.2026 it was the whole phrase, and two cards
    // filled in «1,95 кг» printed «Вага: 1,95 кг кг» -- the sticker appends the
    // unit itself.
    weight: z.string().nullable(),
    // «вага брутто» and «вага короб» out of the plant's own catalogue, under a
    // copy of the same rule. Neither prints on a sticker — only the net weight
    // does — so they are card data a director reads, and no label test moves.
    weight_gross: z.string().nullable(),
    weight_box: z.string().nullable(),
    // ONE unit for all three weights, which is a decision and not an omission:
    // three unit selectors on one card invite «1,95 кг» beside «2100 г» on the
    // same sticker, which is the «кг кг» defect again in a shape where every
    // individual field looks right.
    weight_unit: z.string().nullable(),
    is_active: z.boolean(),
    // null means nobody has said yet, which is not the same as zero: the box
    // form asks rather than dividing an order into infinitely many boxes.
    units_per_box: z.number().nullable(),
    // The article taken apart: series groups, cells per group, the form factor
    // of the cell, the cell's code out of the directory, and the revision.
    //
    // **All five are null together or all five are set**, which the schema
    // cannot state and `ck_battery_configs_parts_together` does. Five nulls is a
    // legal and frequent answer — the card was named by hand, or it names a
    // cell the directory has never heard of — and the panel says so rather than
    // drawing a builder over five empty fields. Such a card prints, counts and
    // pays exactly as it always did; what it does not do is offer the label
    // lines the constructor derives from a cell's electrical values.
    cells_series: z.number().nullable(),
    cells_parallel: z.number().nullable(),
    form_factor: z.string().nullable(),
    cell_code: z.string().nullable(),
    // The integer the column holds, never the «01» that `compose()` prints it
    // as: that spelling belongs to the article and to nothing else, which is
    // what makes «-001» and «-01» the same revision rather than two strings
    // that merely look alike.
    revision: z.number().nullable(),
    // The six catalogue fields a director types by hand, and since «Ж-3» the
    // importer can fill from a spreadsheet as well. Empty is still the ordinary
    // state of a card nobody has described, not a load that failed.
    display_name: z.string().nullable(),
    modification: z.string().nullable(),
    options: z.string().nullable(),
    geometry: z.string().nullable(),
    cell_layout: z.string().nullable(),
    video_url: z.string().nullable(),
    // The three bench facts («Ж-3»). MILLIMETRES on the wire and in the column;
    // the card shows centimetres and converts at its own edge (`cardDraft.ts`),
    // so there is exactly one unit anywhere but on the screen.
    wire_length_mm: z.number().nullable(),
    balancer_length_mm: z.number().nullable(),
    weld_strip: z.string().nullable(),
    // «Р-19»: the sticker the print tab offers first; null = not chosen.
    // Optional for the reason `media` is: a card cached before the field.
    preferred_label_kind: BatteryLabelKindSchema.nullable().optional(),
    label_lines: z.array(BatteryLabelLineSchema),
    // See `MaterialSchema.media` for why this one key is optional.
    media: CatalogMediaSchema.optional(),
    /** «Ж-8»: the colour the card is drawn in; null is neutral, absent is an older server. */
    color: BatteryColorSchema.nullable().optional(),
    color_group: z.object({ id: z.number(), name: z.string() }).nullable().optional(),
    color_override: z.string().nullable().optional(),
    // «Ж-1f»: the card's own layout for its article on the stickers, and how
    // many lines the article takes on the big label with it (null: the label
    // refuses the name). Optional: a card cached before the columns.
    label_title_break: z.number().nullable().optional(),
    label_title_font: TitleFontSchema.nullable().optional(),
    label_title_lines: z.number().nullable().optional(),
});
export type BatteryConfig = z.infer<typeof BatteryConfigSchema>;

/**
 * What the importer says a workbook would do, or has just done («Ж-3»).
 *
 * The same shape for both calls on purpose. A preview and an apply differ by
 * one query parameter and by nothing a reader can see, so the panel draws one
 * table and the totals sentence above it tells the person which of the two
 * they are looking at.
 *
 * `old` and `new` are typed loosely because a change carries whatever the
 * column holds — a number for a norm, a string for a weight, a boolean for
 * «активна» — and a union that spelled all three would have to be widened
 * every time a column joins the importer.
 */
export const ImportChangeSchema = z.object({
    field: z.string(),
    /** What the field is called on the card, so the row reads as the screen does. */
    label_uk: z.string(),
    old: z.unknown(),
    new: z.unknown(),
});

export const ImportRowSchema = z.object({
    /** The row number in the workbook, so a person can go and look at it. */
    row: z.number(),
    article: z.string(),
    action: z.enum(['create', 'update', 'skip', 'error']),
    changes: z.array(ImportChangeSchema),
    /** Read and not written: a cross-check that disagrees, an option truncated. */
    warnings: z.array(z.string()),
    error: z.string().nullable(),
});
export type ImportRow = z.infer<typeof ImportRowSchema>;

export const ImportReportSchema = z.object({
    sheet: z.string(),
    header_row: z.number(),
    columns: z.array(
        z.object({
            column: z.string(),
            header: z.string(),
            /** null = the importer does not know this column. */
            field: z.string().nullable(),
            label_uk: z.string().nullable(),
            /** Recognised, deliberately not written, and why. */
            ignored_reason: z.string().nullable(),
        }),
    ),
    rows: z.array(ImportRowSchema),
    totals: z.object({
        create: z.number(),
        update: z.number(),
        skip: z.number(),
        error: z.number(),
    }),
    unknown_columns: z.array(z.string()),
    ignored_columns: z.array(z.object({ header: z.string(), reason: z.string() })),
    /** Cell codes the article named and `battery_cells` does not hold. */
    unresolved_cells: z.array(z.string()),
});
export type ImportReport = z.infer<typeof ImportReportSchema>;

/** One line of a card's bill of material, with the shelf it points at. */
export const BatteryComponentSchema = z.object({
    material_id: z.number(),
    material_name: z.string(),
    unit: z.string(),
    /** The material's `kind`, so the editor can group the list it draws. */
    kind: z.string().nullable(),
    quantity_per_unit: z.number(),
});
export type BatteryComponent = z.infer<typeof BatteryComponentSchema>;

/**
 * What one post earns per unit built above the norm on this battery.
 *
 * Kopecks and an integer, like every other money column here: the owner's own
 * example was «20,50», and two decimal places of a currency carried as a float
 * is how a fortnight's total ends a kopeck away from the sum of its days. The
 * form takes hryvnia with a comma and converts before sending.
 *
 * **Nothing computes with these rows yet** — the payroll that reads them is
 * «З-7» — and the card says so in as many words, because a field that looks
 * like it changes pay and does not is worse than no field at all.
 */
export const BatteryRoleBonusSchema = z.object({
    specialization_code: z.string(),
    bonus_kopecks: z.number(),
});
export type BatteryRoleBonus = z.infer<typeof BatteryRoleBonusSchema>;

/**
 * What this card used to be called, newest first.
 *
 * Nothing else in the database can answer «як ця картка називалася раніше», and
 * the question is asked the moment a report carries two names for one product:
 * a rename leaves past output under the old name on purpose, because that is
 * what the foreman submitted and what payroll was computed from.
 */
export const BatteryRenameSchema = z.object({
    old_name: z.string(),
    new_name: z.string(),
    renamed_at: z.string(),
    renamed_by_name: z.string(),
});
export type BatteryRename = z.infer<typeof BatteryRenameSchema>;

/**
 * What already refers to this card, in the four numbers the dialogs quote.
 *
 * Output is counted in SHIFTS rather than in rows — «виробіток за 12 змін» is
 * what the person deciding recognises — and by name, which is the only key
 * `work_logs` has ever had. The rename and delete dialogs both quote these
 * back: a confirmation that does not name the real figures is a confirmation
 * nobody reads twice.
 */
export const BatteryUsageSchema = z.object({
    work_log_shifts: z.number(),
    work_log_units: z.number(),
    specs: z.number(),
    label_lines: z.number(),
});
export type BatteryUsage = z.infer<typeof BatteryUsageSchema>;

/**
 * Everything the card editor needs that the catalogue list does not carry.
 *
 * One route and not four (A11). The modal opens on a card and needs its bill of
 * material, its bonuses, its old names and what refers to it all at once, and
 * four round trips on open is the shape that made the print screen slow before
 * the catalogue list was rewritten into two queries.
 */
/**
 * How a name prints on the four stickers, before anybody saves it («Ж-1e»).
 *
 * Laid out on the server by the label builders themselves, so the note under
 * the article field and the print cannot disagree: per label kind, how many
 * lines the name takes on the roll that kind goes to today, and the sentence
 * that says so. `problem` is the sentence a save would be refused with.
 */
export const TitleFitLabelSchema = z.object({
    kind: z.string(),
    caption: z.string(),
    lines: z.number().nullable(),
    note: z.string(),
    // «Ж-1f»: the face the article prints in on this sticker, and whether the
    // card's own setting laid it out (false: the automatic order did).
    font: z.string().optional(),
    by_setting: z.boolean().optional(),
    // «НЛ-3b»: the card's line for this sticker -- one line, two lines, the
    // estimate's warning or the engine's refusal -- and which of those it is.
    fit: z.string().optional(),
    fit_state: z.enum(['one', 'two', 'warn', 'refused', 'none']).optional(),
});
/** The card's own layout for its article: both null is «Автоматично». */
export interface TitleSettingDraft {
    /** How many words print on the first line; 1..7. */
    break: number | null;
    font: TitleFont | null;
}

export const TitleFitSchema = z.object({
    chars: z.number(),
    by_scheme: z.boolean(),
    problem: z.string().nullable(),
    labels: z.array(TitleFitLabelSchema),
    // «Ж-1f». The setting as it applies to this name (a break past the last
    // word reads as automatic), whether the AUTOMATIC layout splits the name
    // on any sticker, and the faces measured on the plant's heads. Optional:
    // an empty name is answered without them.
    setting: z
        .object({ break: z.number().nullable(), font: TitleFontSchema.nullable() })
        .optional(),
    auto_split: z.boolean().optional(),
    measured_fonts: z.array(z.string()).optional(),
});
export type TitleFit = z.infer<typeof TitleFitSchema>;

export const BatteryDetailsSchema = z.object({
    components: z.array(BatteryComponentSchema),
    bonuses: z.array(BatteryRoleBonusSchema),
    renames: z.array(BatteryRenameSchema),
    usage: BatteryUsageSchema,
});
export type BatteryDetails = z.infer<typeof BatteryDetailsSchema>;

/**
 * «КЯ-18»: the tasks a card keeps a norm for, as the server names them — two
 * since «У-5b» (13.11.2026): assembly and testing have no norm.
 */
export const NormTaskSchema = z.enum(['soldering', 'welding']);
export type NormTask = z.infer<typeof NormTaskSchema>;

/**
 * The row written last for a task when a newer dated row shadows it from today
 * («КЯ-18c»): its norm, the day it runs from (null at the floor of the record)
 * and the day before the next row by date, where it ends.
 */
export const NormCorrectionSchema = z.object({
    norm: z.number().nullable(),
    from: z.string().nullable(),
    to: z.string(),
});
export type NormCorrection = z.infer<typeof NormCorrectionSchema>;

/**
 * A card's norms as dated rows («КЯ-18»): today's per task with the date its row
 * runs from, and every row the card ever had, the latest «діє з» first. `norm`
 * null is «не задана» from that date; `valid_from` null is a row at the floor
 * of the record — the seed or a card's first row, «від початку обліку»
 * («КЯ-18b», «КЯ-18c»). `correction` is a shadowed correction, else null.
 */
export const BatteryNormsSchema = z.object({
    in_force: z.array(
        z.object({
            task: NormTaskSchema,
            norm: z.number().nullable(),
            valid_from: z.string().nullable(),
            // Optional so an answer from a server one build older still parses.
            correction: NormCorrectionSchema.nullable().optional(),
        }),
    ),
    history: z.array(
        z.object({
            id: z.number(),
            task: NormTaskSchema,
            norm: z.number().nullable(),
            valid_from: z.string().nullable(),
            set_at: z.string(),
            set_by_name: z.string(),
            note: z.string().nullable(),
        }),
    ),
});
export type BatteryNorms = z.infer<typeof BatteryNormsSchema>;

/**
 * One kind of cell — «EVE50E», «50S», «P42A» — and what it can do.
 *
 * `code` is the fourth field of every article, which is what makes this a
 * directory the constructor picks from rather than free text on the card: a
 * cell code spelled two ways is two batteries in every report.
 *
 * `manufacturer_code` is the raw column, which is what the form edits and what
 * the dropdown preselects; `manufacturer` is what gets printed and is never
 * null — a cell with no maker is a state the plant is really in (the three
 * prismatic cards, and every code the migration lifted out of a legacy name),
 * not a gap for a renderer to guess at.
 *
 * The three electrical values are nullable and ship empty. They are what the
 * «Ємність», «Напруга» and «Струмовіддача» label lines are derived from, so a
 * cell missing any of them offers no derived lines at all and the card names
 * which cell is short of what.
 */
export const BatteryCellSchema = z.object({
    id: z.number(),
    code: z.string(),
    manufacturer_code: z.string().nullable(),
    manufacturer: z.string(),
    model: z.string().nullable(),
    form_factor: z.string(),
    chemistry: z.string().nullable(),
    capacity_mah: z.number().nullable(),
    nominal_voltage_mv: z.number().nullable(),
    max_discharge_ma: z.number().nullable(),
    datasheet_url: z.string().nullable(),
    is_active: z.boolean(),
    /**
     * «Матеріал складу» («Ж-10»): the shelf the cell is bought onto, and what
     * the card and «Комплектуючі» print for it — null together when the cell
     * is not linked. Optional, so an older server's answer still parses.
     */
    material_id: z.number().nullable().optional(),
    material_name: z.string().nullable().optional(),
    material_unit: z.string().nullable().optional(),
    // See `MaterialSchema.media` for why this one key is optional.
    media: CatalogMediaSchema.optional(),
});
export type BatteryCell = z.infer<typeof BatteryCellSchema>;

/**
 * Whose cells the plant buys — the list the cell form's dropdown holds.
 *
 * Retired makers are left out by the server for the reason retired weight units
 * are: this list is read inside a form choosing the maker of a NEW cell, and
 * one the plant stopped buying from is a wrong answer waiting in a dropdown.
 * `code` is transliterated from the name on the server, never typed.
 */
export const CellManufacturerSchema = z.object({
    id: z.number(),
    code: z.string(),
    name: z.string(),
    display_order: z.number(),
    is_active: z.boolean(),
});
export type CellManufacturer = z.infer<typeof CellManufacturerSchema>;

/**
 * What kind of part a warehouse material is, in the warehouse's own order.
 *
 * `label_uk` is what a person reads and `code` is derived from it — the same
 * arrangement the posts dictionary has, because the database stores no
 * Cyrillic codes.
 */
export const MaterialKindSchema = z.object({
    id: z.number(),
    code: z.string(),
    label_uk: z.string(),
    display_order: z.number(),
    is_active: z.boolean(),
});
export type MaterialKind = z.infer<typeof MaterialKindSchema>;

/**
 * One line of the shop-floor sound self-check.
 *
 * `name` is a code, not a sentence: the Ukrainian lives on the server, where
 * the runbook reference belongs with the check that failed, and a test on
 * either side asserts the code.
 */
export const AudioCheckSchema = z.object({
    name: z.enum(['sink', 'decoder', 'player', 'speech']),
    ok: z.boolean(),
    detail: z.string(),
});
export type AudioCheck = z.infer<typeof AudioCheckSchema>;

export const ActionLogSchema = z.object({
    id: z.number(),
    admin: z.string(),
    action: z.string(),
    desc: z.string(),
    /** «21.08 14:31» — what the row shows. */
    time: z.string(),
    /**
     * The same instant in ISO, which is what makes the journal searchable by
     * year and by day. Nullable because a row written before the timestamp
     * default existed has none, and optional so a server that has not been
     * redeployed yet still validates.
     */
    at: z.string().nullable().optional(),
});
export type ActionLog = z.infer<typeof ActionLogSchema>;

/**
 * The journal for a period («Ж-7»): the newest lines of it, how many the
 * period holds, and when the journal's first line was written — the day
 * «Весь час» fills into «від». Only a request with a date gets this shape;
 * without one the route answers the plain list, as the overview reads it.
 */
const ActionLogPeriodSchema = z.object({
    data: z.array(z.unknown()),
    total: z.number(),
    first_at: z.string().nullable(),
});
export interface ActionLogPeriod {
    rows: ActionLog[];
    total: number;
    firstAt: string | null;
}

/**
 * One payroll workbook that was actually generated, and what it was priced with.
 *
 * Two copies of the same period used to differ with nothing saying why (audit
 * 26.08.2026, H-2), so the server records every run. A run made since «Щ»
 * carries `pricing_note` — the stamp's sentence — and no pair; an older one
 * carries its pair and the high-rate codes.
 */
export const SalaryRunSchema = z.object({
    id: z.number(),
    period_start: z.string(),
    period_end: z.string(),
    generated_at: z.string(),
    /** The name as it was then: the person may since have left. */
    generated_by: z.string().nullable(),
    rate_high: z.number().nullable(),
    rate_low: z.number().nullable(),
    /** Post CODES, as the dictionary held them — labels can be renamed. */
    high_rate_codes: z.array(z.string()),
    pricing_note: z.string().nullish(),
    row_count: z.number(),
    total_hours: z.number(),
    total_salary: z.number(),
});
export type SalaryRun = z.infer<typeof SalaryRunSchema>;

/**
 * One rate of the list «Ставки зарплати» («Щ», 16.10.2026).
 *
 * The amount is dated: `amount_now` from `valid_from_now`, and `next` the
 * entry that has not started yet. `people` counts the non-archived persons
 * whose post is on the rate — personal rates excluded. A retired rate prices
 * nothing live (no post may point at it) and comes back through «Повернути».
 */
export const PayRateRowSchema = z.object({
    id: z.number(),
    label: z.string(),
    amount_now: z.number().nullable(),
    valid_from_now: z.string().nullable(),
    next: z.object({ amount: z.number(), valid_from: z.string() }).nullable(),
    posts: z.array(z.object({ code: z.string(), label: z.string() })),
    people: z.number(),
    is_default: z.boolean(),
    retired_at: z.string().nullable(),
});
export type PayRateRow = z.infer<typeof PayRateRowSchema>;

/** The card: every rate, and the personal rates in force today. */
export const PayRatesListSchema = z.object({
    rates: z.array(PayRateRowSchema),
    personal: z.array(
        z.object({
            worker_id: z.number(),
            full_name: z.string(),
            amount: z.number(),
            valid_from: z.string(),
        }),
    ),
});
export type PayRatesList = z.infer<typeof PayRatesListSchema>;

/**
 * Which days the merged reports are allowed onto Google Drive, and whether
 * today has been skipped.
 *
 * `skip_upload_date` is the date itself rather than a flag, and `today` travels
 * beside it so the panel can say «сьогодні пропущено» without asking the
 * browser's clock — the plant runs on Kyiv time and a laptop may not.
 */
export const ExportUploadSettingsSchema = z.object({
    days: z.object({
        upload_mon: z.boolean(),
        upload_tue: z.boolean(),
        upload_wed: z.boolean(),
        upload_thu: z.boolean(),
        upload_fri: z.boolean(),
        upload_sat: z.boolean(),
        upload_sun: z.boolean(),
    }),
    skip_upload_date: z.string().nullable(),
    /**
     * The last day of the pause, inclusive («К-N1»). NULL beside a start still
     * means that one day — every row written before the column meant exactly
     * that — so the panel resolves the end as `skip_upload_until ?? start`.
     */
    skip_upload_until: z.string().nullable(),
    today: z.string(),
});
export type ExportUploadSettings = z.infer<typeof ExportUploadSettingsSchema>;
export type UploadDay = keyof ExportUploadSettings['days'];

/**
 * The unpaid days of one rate («Щ»): the pay panel shows one line per rate in
 * the selection, narrowed to the ticked days from the per-day figures.
 */
export const DebtByRateSchema = z.object({
    label: z.string(),
    amount: z.number(),
    source: z.string(),
    days: z.number(),
    hours: z.number(),
    total: z.number(),
});
export type DebtByRate = z.infer<typeof DebtByRateSchema>;

/** «Р-27y»: one shipped day as the pay read names it (`exported_day.shipped_days`). */
export const ShippedDaySchema = z.object({
    exported_at: z.string().nullable(),
    triggered_by_name: z.string().nullable(),
    revision: z.number().nullable(),
    next_revision: z.number(),
    file_name: z.string().nullable(),
});
export type ShippedDay = z.infer<typeof ShippedDaySchema>;

export const WorkerPaymentsSchema = z.object({
    worker: z.object({
        id: z.number(),
        full_name: z.string(),
        specialization: z.string().nullable(),
        is_archived: z.boolean(),
        /** «M2-21a»: the reader's own card, and the reader is barred from editing it. */
        own_hours_locked: z.boolean().optional(),
    }),
    month: z.string(),
    /** «Щ»: the person's rate today — his own, his post's, or the default. */
    rate_now: DayRateSchema,
    /** The days of the month on screen — worked days only, absences are not days. */
    days: z.array(PayDaySchema),
    /**
     * Days the month settled as «не був», with the reason CODE — the label
     * dictionary is ABSENCE_REASONS on this side. Month-bounded, unlike the
     * debt: an absence owes nothing and only explains a gap that is on screen.
     */
    absences: z.array(
        z.object({ date: z.string(), reason: z.string(), exported: z.boolean().optional() }),
    ),
    /**
     * Every unpaid day ever, oldest first. What «Оплатити зараз» offers — an
     * `untracked` one too («БХ-5»): paying an old day stays possible.
     */
    unpaid: z.array(PayDaySchema),
    /**
     * «БХ-5»: «Виплати ведуться з», ISO; null = no debt is counted (`debt` is
     * then zero); absent from an older server, which counts as before.
     */
    payouts_from: z.string().nullish(),
    debt: z.object({
        days: z.number(),
        hours: z.number(),
        amount: z.number(),
        oldest: z.string().nullable(),
        by_rate: z.array(DebtByRateSchema),
    }),
    /**
     * «Р-27y» (P-228 D3): the dates on screen that are on Drive, each with what
     * the «Х-9» confirmation says first, so the pay window stands it open at
     * once. Office only; absent from an older server.
     */
    shipped_days: z.record(z.string(), ShippedDaySchema).optional(),
    /** «Р-27y»: whether this reader may change a shipped day (`correct_exported_day`). */
    may_correct_exported: z.boolean().optional(),
});
export type WorkerPayments = z.infer<typeof WorkerPaymentsSchema>;

/** «БХ-5»: the answer of `PUT /director/payments/settings`. */
export const PayoutSettingsSchema = z.object({ payouts_from: z.string().nullable() });
export type PayoutSettings = z.infer<typeof PayoutSettingsSchema>;

export const PaymentsRowSchema = z.object({
    worker_id: z.number(),
    full_name: z.string(),
    specialization: z.string().nullable(),
    /**
     * «Р-21»: the post's name and group, and the person's «Оформлення», so the
     * grid filters by them. From the server because the viewer holds
     * `export_salary`, which does not open the post dictionary. Optional for
     * an older server, whose rows then fall under «усі».
     */
    post_label: z.string().nullable().optional(),
    group_code: z.string().nullable().optional(),
    employment_kind: z.string().nullable().optional(),
    is_archived: z.boolean(),
    /**
     * WHY they are off the roster, for the mark beside the name («К-N16b»).
     *
     * The grid goes on paying for days already worked, so somebody who did not
     * pass a trial is still a row here — and the owner asked that the word
     * «Архів» never stand beside that person. Null for everybody archived
     * before the column existed, which reads as «Архів» like any leaver.
     */
    archive_reason: z.string().nullable().optional(),
    /**
     * Keyed by ISO date («Р-21»: a period may cross the end of a month, and a
     * day-of-month key would then name two days). A missing key means
     * «не працював».
     */
    cells: z.record(
        z.string(),
        z.object({
            hours: z.number(),
            amount: z.number(),
            paid: z.boolean(),
            /** «БХ-5»; optional for an older server (`payStateOf`). */
            pay_state: PayStateSchema.optional(),
            /** «Р-12»: the same pair `PayDaySchema` carries, on the grid cell. */
            marked_by: z.string().nullish(),
            marked_at: z.string().nullish(),
        }),
    ),
    period_hours: z.number(),
    period_amount: z.number(),
    /** NOT bounded by the period on screen — see the panel's own note. */
    debt_days: z.number(),
    debt_amount: z.number(),
});
export type PaymentsRow = z.infer<typeof PaymentsRowSchema>;

/**
 * The whole plant's payments over a period: a calendar month, or any stretch
 * up to 92 days («Р-21»). `month` is set only when the period is exactly one
 * calendar month; `days` are the columns, in order.
 */
export const PaymentsGridSchema = z.object({
    start: z.string(),
    end: z.string(),
    month: z.string().nullable(),
    days: z.array(z.string()),
    /** The post groups the filter offers, named by the server. */
    groups: z.array(z.object({ code: z.string(), label: z.string() })),
    /** «БХ-5»: «Виплати ведуться з»; null = no debt counted; absent = an older server. */
    payouts_from: z.string().nullish(),
    people: z.array(PaymentsRowSchema),
    totals: z.object({
        debt_days: z.number(),
        debt_amount: z.number(),
        period_amount: z.number(),
    }),
});
export type PaymentsGrid = z.infer<typeof PaymentsGridSchema>;

/**
 * The office worklist: everything the shop floor has asked for.
 *
 * Two lists rather than one flagged one, because they are read in opposite
 * orders — the open ones oldest first (whoever has waited longest is on top),
 * the answered ones newest first: the tail somebody scrolls to check
 * «а що з учорашнім?».
 */
export const WorkerRequestsBoardSchema = z.object({
    open: z.array(WorkerRequestSchema),
    closed: z.array(WorkerRequestSchema),
    // «ЗК-1» D11: the kinds this reader's rights cover — the panel draws only
    // their parts. Absent from an older server: every kind, as before.
    kinds: z.array(WorkerRequestSchema.shape.kind).optional(),
});
export type WorkerRequestsBoard = z.infer<typeof WorkerRequestsBoardSchema>;

export const ShiftLiveStatusSchema = z.object({
    foreman_id: z.number(),
    foreman_name: z.string(),
    shift_id: z.number().nullable(),
    status: z.enum(['not_started', 'draft', 'closed', 'exported']),
    submitted_at: z.string(),
    // HH:MM of the last tablet autosave, '-' when the panel was never touched.
    // Draft + activity renders as «Бригадир в процесі».
    last_activity: z.string().optional(),
});
export type ShiftLiveStatus = z.infer<typeof ShiftLiveStatusSchema>;

export const DayExportRevisionSchema = z.object({
    // 1 is the ordinary evening export; 2 and up are corrections.
    revision: z.number(),
    file_name: z.string().nullable(),
    drive_link: z.string().nullable(),
    worklog_file_name: z.string().nullable(),
    worklog_link: z.string().nullable(),
    // Absent on rows the migration backfilled for days exported before this
    // history existed — those know their number and nothing else.
    created_at: z.string().nullable(),
    // «Р-23»: who pressed «Фінальне зведення дня». null is the scheduler — the
    // 17:40 job or the hourly catch-up — and every export older than the column.
    triggered_by_name: z.string().nullable(),
});
export type DayExportRevision = z.infer<typeof DayExportRevisionSchema>;

export const DayExportStateSchema = z.object({
    work_date: z.string(),
    is_exported: z.boolean(),
    /** Pulled back for a correction and not yet re-uploaded. */
    is_reopened: z.boolean(),
    closed_shifts: z.number(),
    last_revision: z.number().nullable(),
    next_revision: z.number(),
    exports: z.array(DayExportRevisionSchema),
});
export type DayExportState = z.infer<typeof DayExportStateSchema>;

export const PrintMatrixItemSchema = z.object({
    author: z.string(),
    printed_for: z.array(z.object({ target: z.string(), amount: z.number() })),
    total_by_author: z.number(),
});
export type PrintMatrixItem = z.infer<typeof PrintMatrixItemSchema>;

export const DirectorAnalyticsSchema = z.object({
    global_trends: z.object({
        today: z.number(),
        last_3_days: z.number(),
        last_7_days: z.number(),
    }),
    worker_totals: z.record(
        z.string(),
        z.object({ total: z.number(), roles: z.record(z.string(), z.number()) }),
    ),
    print_matrix: z.array(PrintMatrixItemSchema),
});
export type DirectorAnalytics = z.infer<typeof DirectorAnalyticsSchema>;

export const LiveAttendanceMarkSchema = z.object({
    att_id: z.number(),
    foreman: z.string(),
    is_present: z.boolean(),
    hours: z.number(),
    minutes: z.number(),
    // Hours as they stand *right now* for a shift still in progress: the
    // backend caps the foreman's optimistic entry at the time actually elapsed.
    live_hours: z.number(),
    live_minutes: z.number(),
    absence_reason: z.string().nullable().optional(),
    // The foreman's note on the mark — shown in the dossier and roster tooltip.
    comment: z.string().nullable().optional(),
    submitted_at: z.number().optional(),
    // When THIS person was decided about, ISO with the Kyiv offset. Distinct
    // from `submitted_at`, which is when the whole statement was handed in —
    // one value shared by every row in it, and absent while it is a draft.
    // Nullable: rows that predate the column have no honest time, and the
    // calendar then names the marker without an hour.
    marked_at: z.string().nullable().optional(),
    // Written by the foreman submitting his own shift, not by a person marking
    // him — any manual mark outranks it in the payroll merge.
    is_auto: z.boolean().optional(),
    // From a shift still in draft: not submitted yet, badged «Попередньо».
    is_preliminary: z.boolean().optional(),
    // Set by «Перезаписати явку»: the tablet may no longer overwrite this
    // mark, and the merge takes it instead of the smallest figure. Formatted
    // Kyiv time, or null for an ordinary mark. Since «Х-8» (07.10.2026) the
    // lock lands only in the shifts that already held the person, else in the
    // actor's own one — `locked_by_name` names who wrote it.
    locked_at: z.string().nullable().optional(),
    locked_by_id: z.number().nullable().optional(),
    locked_by_name: z.string().nullable().optional(),
    // «Х-10»: the row lives in the per-date management shift — a manager
    // marked somebody no foreman holds. `foreman` then reads the label, and
    // the author is `corrected_by_name`.
    is_management: z.boolean().optional(),
    corrected_by_name: z.string().nullable().optional(),
    // «ДФ-3»: the person's own mark kept in the management shift — unlocked and
    // written by the person themselves; printed «власна відмітка».
    is_own: z.boolean().optional(),
});
export type LiveAttendanceMark = z.infer<typeof LiveAttendanceMarkSchema>;

/** One person's day as the merge settles it — `core.timesheet.consolidate_attendance`. */
export const MergedDaySchema = z.object({
    is_present: z.boolean(),
    hours: z.number(),
    minutes: z.number(),
    absence_reason: z.string().nullable(),
});
export type MergedDay = z.infer<typeof MergedDaySchema>;

export const LiveAttendanceRowSchema = z.object({
    // The id is the join key to the staff roster — matching by full_name
    // collapsed two same-named workers into one card.
    worker_id: z.number(),
    worker_name: z.string(),
    specialization: z.string(),
    marks: z.array(LiveAttendanceMarkSchema),
    // True when two foremen marked the same person differently — the case the
    // 17:40 merge cannot resolve on its own.
    has_conflict: z.boolean(),
    // The director has settled this day: the merge stops looking for the
    // smallest figure and takes his. Optional so an older backend, or a
    // fixture written before batch 12, still parses.
    is_locked: z.boolean().optional(),
    // «Р-22»: what the day settles to under the director's rule in
    // «Система» → «Правила злиття явки» — the figure the export pays if these
    // marks stand. The dossier marks the variant that matches it «У звіт піде».
    // Optional so an older backend still parses; the dossier then marks nothing.
    merged: MergedDaySchema.nullable().optional(),
});
export type LiveAttendanceRow = z.infer<typeof LiveAttendanceRowSchema>;

export const PhasePointSchema = z.object({
    name: z.string(),
    Кількість: z.number(),
});
export type PhasePoint = z.infer<typeof PhasePointSchema>;

/**
 * One person's output for a day — «хто скільки зробив».
 *
 * `good` is already net of scrap and `defect_rate` is a share of everything
 * built, both computed by core/output.py on the server. The panel does no
 * arithmetic of its own on purpose: every screen that summed these rows its own
 * way is how a doubled total stayed invisible for months.
 */
export const WorkerOutputRowSchema = z.object({
    // null for a worker deleted mid-day, whose output the report still keeps.
    worker_id: z.number().nullable(),
    full_name: z.string(),
    specialization: z.string(),
    good: z.number(),
    defect: z.number(),
    defect_rate: z.number(),
});
export type WorkerOutputRow = z.infer<typeof WorkerOutputRowSchema>;

const QualityBucketSchema = z.object({
    good: z.number(),
    defect: z.number(),
    defect_rate: z.number(),
});

export const QualityAnalyticsSchema = z.object({
    period: z.object({ from: z.string(), to: z.string() }),
    totals: QualityBucketSchema,
    by_worker: z.array(QualityBucketSchema.extend({ full_name: z.string() })),
    by_battery: z.array(QualityBucketSchema.extend({ battery_name: z.string() })),
    by_reason: z.array(QualityBucketSchema.extend({ reason: z.string() })),
    by_stage: z.array(QualityBucketSchema.extend({ stage: z.string() })),
});
export type QualityAnalytics = z.infer<typeof QualityAnalyticsSchema>;

/** One editable scrap reason, as the director's dictionary view sends it. */
export const DefectReasonRowSchema = z.object({
    id: z.number(),
    code: z.string(),
    is_retired: z.boolean(),
});
export type DefectReasonRow = z.infer<typeof DefectReasonRowSchema>;

/**
 * The three thresholds of the quality signals («АВ-1»): the defect share that
 * tells the foreman, the days it is counted over, and the refused scans in a
 * row that send him to the table. One row on the server, `production_settings`.
 */
export const QualityAlertSettingsSchema = z.object({
    defect_alert_percent: z.number(),
    defect_alert_window_days: z.number(),
    refusal_streak: z.number(),
    // Read-only: below this many packs no share is told, whatever it is.
    min_packs: z.number(),
});
export type QualityAlertSettings = z.infer<typeof QualityAlertSettingsSchema>;
/** What the card sends: the three numbers, not the server's fixed floor. */
export type QualityAlertThresholds = Omit<QualityAlertSettings, 'min_packs'>;

/** One signal the floor was sent, as `quality_alerts` keeps it. */
export const QualityAlertRowSchema = z.object({
    id: z.number(),
    at: z.string(),
    kind: z.enum(['person', 'article', 'streak']),
    kind_label: z.string(),
    // null once the person, card or table is gone; the text still names it.
    full_name: z.string().nullable(),
    battery_name: z.string().nullable(),
    workplace_label: z.string().nullable(),
    window_days: z.number().nullable(),
    defects: z.number(),
    total: z.number().nullable(),
    percent: z.number().nullable(),
    threshold: z.number(),
    text: z.string(),
    recipients: z.number(),
});
export type QualityAlertRow = z.infer<typeof QualityAlertRowSchema>;

export const QualityAlertsSchema = z.object({
    settings: QualityAlertSettingsSchema,
    alerts: z.object({
        total: z.number(),
        capped: z.boolean(),
        rows: z.array(QualityAlertRowSchema),
    }),
});
export type QualityAlerts = z.infer<typeof QualityAlertsSchema>;

export interface DirectorAttendanceUpdate {
    is_present: boolean;
    hours: number;
    minutes: number;
    absence_reason: string | null;
    /** «Х-9»: the answer to a `day_exported` refusal, with its written reason. */
    confirm_correction?: boolean;
    reason?: string;
}

const DayMarkSchema = z.object({
    is_present: z.boolean(),
    hours: z.number(),
    minutes: z.number(),
});

/**
 * «Х-9»: the 409 a holder of `correct_exported_day` gets for a write on a day
 * already on Drive — the facts the modal renders as its own confirmation. The
 * money pair is absent when the person has no rate the payroll can price.
 */
export const DayExportedSchema = z.object({
    code: z.literal('day_exported'),
    detail: z.string(),
    work_date: z.string(),
    exported_at: z.string().nullable(),
    triggered_by_name: z.string().nullable(),
    revision: z.number().nullable(),
    next_revision: z.number(),
    files: z.array(z.object({ name: z.string().nullable(), link: z.string().nullable() })),
    worker_name: z.string().optional(),
    before: DayMarkSchema.nullable().optional(),
    after: DayMarkSchema.nullable().optional(),
    pay_before: z.number().optional(),
    pay_after: z.number().optional(),
});
export type DayExported = z.infer<typeof DayExportedSchema>;

/** The `day_exported` facts out of a refused write, or null for any other error. */
export function dayExportedFrom(error: unknown): DayExported | null {
    if (!(error instanceof ApiError) || error.code !== 'day_exported') return null;
    const parsed = DayExportedSchema.safeParse(error.data);
    return parsed.success ? parsed.data : null;
}

/** One row of the dossier's «Історія змін явки» — who rewrote whose day. */
export const AttendanceHistoryEntrySchema = z.object({
    id: z.number(),
    work_date: z.string(),
    actor_name: z.string(),
    action: z.string(),
    // Ready-to-render Ukrainian summary composed by the backend at write time.
    details: z.string(),
    created_at: z.string().nullable(),
});
export type AttendanceHistoryEntry = z.infer<typeof AttendanceHistoryEntrySchema>;

export const WeightUnitSchema = z.object({
    id: z.number(),
    code: z.string(),
});
export type WeightUnit = z.infer<typeof WeightUnitSchema>;

/**
 * One battery card, whole, on both the create and the edit route.
 *
 * Every column the card owns, and no field means «leave this alone»: the server
 * writes the payload as it stands, so an omitted key lands as NULL. That is why
 * the nine fields below `units_per_box` are not optional — until 07.09.2026 this
 * type carried only the five the form of 20.08.2026 had, and saving any card
 * wrote NULL over `norm_weld`, both extra weights and all six description
 * columns. The two lists edited as lists of their own — the components and the
 * role bonuses — are NOT here: they became sub-resources with their own
 * full-replacement PUTs (A1), because one payload carrying two different
 * omission rules cannot be read correctly from the client side.
 */
export interface BatteryConfigPayload {
    // The article, and the whole of the card's identity. The edit route refuses
    // a name that differs from the stored one with `code="article_immutable"`:
    // a typo is «Перейменувати», a variant is «Нова ревізія». Any one line of
    // text up to 48 characters since «Ж-1e».
    name: string;
    // The card's own parts, all four or none («Ж-1e»). Sent, they are kept as
    // given whatever the name says; left out, the server reads them off a name
    // spelled by the scheme, or keeps what the card already has. The form
    // factor is never sent: it comes off the cell.
    cells_series?: number;
    cells_parallel?: number;
    cell_code?: string;
    revision?: number;
    norm: number;
    // «не задана» is a real answer and the only honest default: `norm` reads 1
    // on all twelve live cards because that is what the form shipped with, not
    // because anybody timed a shift.
    norm_weld: number | null;
    // «КЯ-18»: the ISO date a CHANGED norm runs from; null or absent is today.
    // A past date is a correction; the server refuses a future one. A date
    // beside a norm that did not move writes nothing.
    norm_valid_from?: string | null;
    norm_weld_valid_from?: string | null;
    // Digits and at most one separator. The server refuses anything else rather
    // than tidying it, so what is sent here is what the sticker will say.
    weight: string | null;
    weight_gross: string | null;
    weight_box: string | null;
    // One unit for all three weights (`ck_battery_configs_weight_unit`), and the
    // server clears it itself once net, gross and box are all empty.
    weight_unit: string | null;
    is_active: boolean;
    units_per_box: number | null;
    // The six catalogue fields a director types by hand. Empty is the ordinary
    // state — the workbook they were specified against never arrived — so they
    // travel as null rather than as an empty string.
    display_name: string | null;
    modification: string | null;
    options: string | null;
    geometry: string | null;
    cell_layout: string | null;
    video_url: string | null;
    // Millimetres, converted from the centimetres the card asks for.
    wire_length_mm: number | null;
    balancer_length_mm: number | null;
    weld_strip: string | null;
    // «Р-19»: which sticker the print tab offers first; null = «не задано».
    preferred_label_kind: BatteryLabelKind | null;
    // «Ж-1f»: the article on the stickers; both null is «Автоматично».
    label_title_break: number | null;
    label_title_font: TitleFont | null;
    // The whole list every time: the server replaces it wholesale, so a line
    // left out here is a line deleted.
    label_lines: BatteryLabelLine[];
}

/**
 * One line of a bill of material as the editor sends it.
 *
 * Only the two columns the card decides. The name, the unit and the kind come
 * back off the material it points at, and a payload that carried them would be
 * a screen naming a fact about the warehouse it does not own.
 */
export interface BatteryComponentInput {
    material_id: number;
    quantity_per_unit: number;
}

/**
 * One row of the cell directory, as the create and edit forms send it.
 *
 * `code` is refused on the edit route rather than ignored — it is part of every
 * article built on this cell — so the form shows it as read-only once the row
 * exists and still sends it, which keeps one payload type for both doors.
 */
export interface BatteryCellPayload {
    code: string;
    manufacturer_code: string | null;
    model: string | null;
    form_factor: string;
    chemistry: string | null;
    capacity_mah: number | null;
    nominal_voltage_mv: number | null;
    max_discharge_ma: number | null;
    datasheet_url: string | null;
    /** «Матеріал складу»; null unlinks. Left out, the server keeps the link as it is. */
    material_id?: number | null;
}

// ==========================================
// DIRECTOR API CLIENT
// ==========================================

const LoadLevelSchema = z.enum(['ok', 'warning', 'critical']);

const HostCapacitySchema = z.object({
    percent: z.number(),
    level: LoadLevelSchema,
    used_bytes: z.number(),
    total_bytes: z.number(),
});

const DiskScopeSchema = z.enum(['container', 'host']);

/**
 * The disk in its two shapes. It is the one figure of the three a deploy can
 * break by hand — `DISK_METRICS_PATH` and the `/:/hostfs:ro` mount are set in
 * two different files — so a path that is not there comes back as
 * `available: false` with the path that was tried, rather than failing the
 * whole card.
 */
const HostDiskSchema = z.discriminatedUnion('available', [
    HostCapacitySchema.extend({ available: z.literal(true), scope: DiskScopeSchema }),
    z.object({ available: z.literal(false), scope: DiskScopeSchema, path: z.string() }),
]);

/**
 * GET /director/host-load («К-N13»). Each figure arrives with its own level
 * and `level` on top is the worst of the ones that were measured — the
 * thresholds are the server's (`services/host_metrics.py`), not repeated here.
 * `disk.scope` says whose disk it is: `container` until compose mounts the
 * host's root.
 */
export const HostLoadSchema = z.object({
    level: LoadLevelSchema,
    cpu: z.object({ percent: z.number(), level: LoadLevelSchema }),
    memory: HostCapacitySchema,
    disk: HostDiskSchema,
});
export type HostLoad = z.infer<typeof HostLoadSchema>;

/**
 * GET/PUT /director/retention-windows («Ш-5», owner 16.10.2026). One entry per
 * kind of record that may have a window, in the order the card draws them;
 * the registry is the server's (`services/retention_windows.py`), so the card
 * holds no field ids. `days` null is «назавжди». `tonight` is what the 03:10
 * pass would remove under the current window, null when kept forever. `unit`
 * is the noun the kind is counted in, as the three Ukrainian count forms —
 * nominative («потрапляє 1 зміна»); `unit_acc` the accusative («видалити 1 зміну»).
 *
 * Parsed with `validateStrict`, not the lenient `validate`: the card reads
 * nested fields of every entry, and a payload of another version of the site
 * must reach its own error state rather than a TypeError in render — the crash
 * of 16.10.2026 ≈ 12:20, when a card opened before the deploy refetched after it.
 */
const RetentionTallySchema = z.object({
    rows: z.number(),
    oldest: z.string().nullable(),
    until: z.string(),
});
export type RetentionTally = z.infer<typeof RetentionTallySchema>;

export const RetentionKindSchema = z.object({
    code: z.string(),
    label: z.string(),
    explain: z.string(),
    group: z.string(),
    floor: z.number(),
    ceiling: z.number(),
    default_days: z.number().nullable(),
    days: z.number().nullable(),
    changed_at: z.string().nullable(),
    changed_by: z.string().nullable(),
    unit: z.tuple([z.string(), z.string(), z.string()]),
    unit_acc: z.tuple([z.string(), z.string(), z.string()]),
    tonight: RetentionTallySchema.nullable(),
});
export type RetentionKind = z.infer<typeof RetentionKindSchema>;

export const RetentionWindowsSchema = z.object({
    kinds: z.array(RetentionKindSchema),
    night_at: z.string(),
    // The PUT alone answers it — «did anything actually move».
    changed: z.boolean().optional(),
});
export type RetentionWindows = z.infer<typeof RetentionWindowsSchema>;

/** One kind's new window: days, or null for «назавжди». */
export interface RetentionChange {
    kind: string;
    days: number | null;
}

/**
 * GET/PUT /director/merge-settings («Р-22», owner #32, 20.09.2026). How a day
 * two foremen marked differently is settled: `lowest` pays the smaller claim
 * (an absence beats any presence), `highest` the larger one; `absence_order`
 * is the four reason codes, most important first. One row for the plant.
 */
export const HoursRuleSchema = z.enum(['lowest', 'highest']);
export type HoursRule = z.infer<typeof HoursRuleSchema>;

export const MergeSettingsSchema = z.object({
    hours_rule: HoursRuleSchema,
    absence_order: z.array(z.string()),
    // The PUT alone answers it, as on the retention card.
    changed: z.boolean().optional(),
});
export type MergeSettings = z.infer<typeof MergeSettingsSchema>;

/**
 * The «Hik-Connect» card in «Система» («ХК-3»): `GET /director/hik/state` and
 * the answers of its acts. The reconciler is the server's
 * (`services/hik_sync.py`); the card draws the counts, the two lists and the
 * last run as sent, and decides nothing about the portal itself.
 *
 * Parsed with `validateStrict`, the «Система» rule since «Ш-5»: the card reads
 * nested fields of every row, and an answer of another version of the site is
 * the card's own error state, not a TypeError in render.
 *
 * `code` may be null on a portal person (amendment B): the platform's own id
 * (`person_id`) is then the only name the card has for them.
 */
export const HikSettingsSchema = z.object({
    enabled: z.boolean(),
    department_id: z.string().nullable(),
    department_name: z.string().nullable(),
    access_level_id: z.string().nullable(),
    access_level_name: z.string().nullable(),
    archive_department_id: z.string().nullable(),
    archive_department_name: z.string().nullable(),
    updated_at: z.string().nullable(),
    updated_by: z.string().nullable(),
});
export type HikSettings = z.infer<typeof HikSettingsSchema>;

/** One run's report, as the reconciler keeps it in Redis (`SyncReport`). */
export const HikReportSchema = z.object({
    state: z.string(),
    message: z.string(),
    started_at: z.string().nullable(),
    finished_at: z.string().nullable(),
    added: z.number(),
    adopted: z.number(),
    renamed: z.number(),
    granted: z.number(),
    revoked: z.number(),
    faces: z.number(),
    failed: z.number(),
    foreign: z.number(),
    absent: z.number(),
    faces_pending: z.boolean(),
    pending_operation: z.string().nullable(),
});
export type HikReport = z.infer<typeof HikReportSchema>;

export const HikStrangerSchema = z.object({
    id: z.number(),
    code: z.string().nullable(),
    person_id: z.string().nullable(),
    name: z.string(),
    face: z.boolean().nullable(),
});
export type HikStranger = z.infer<typeof HikStrangerSchema>;

export const HikFailedSchema = z.object({
    id: z.number(),
    worker_id: z.number().nullable(),
    full_name: z.string(),
    code: z.string().nullable(),
    person_id: z.string().nullable(),
    error: z.string(),
    attempts: z.number(),
    next_attempt_at: z.string().nullable(),
    // Refused by the plan's cap: drawn inside the cap's block, not as a row.
    cap: z.boolean(),
});
export type HikFailed = z.infer<typeof HikFailedSchema>;

/** Whom a stranger may be linked to: the staff the portal does not hold yet. */
export const HikCandidateSchema = z.object({
    id: z.number(),
    full_name: z.string(),
    unique_code: z.string(),
    specialization: z.string(),
    spec_order: z.number(),
});
export type HikCandidate = z.infer<typeof HikCandidateSchema>;

export const HikStateSchema = z.object({
    keys_configured: z.boolean(),
    quarantine: z.boolean(),
    settings: HikSettingsSchema,
    last_report: HikReportSchema.nullable(),
    counts: z.object({
        staff: z.number(),
        rows: z.number(),
        in_portal: z.number(),
        active: z.number(),
        revoked: z.number(),
        foreign: z.number(),
        ignored: z.number(),
        pending: z.number(),
        failed: z.number(),
        absent: z.number(),
    }),
    foreign: z.array(HikStrangerSchema),
    ignored: z.array(HikStrangerSchema),
    failed: z.array(HikFailedSchema),
    // Amendments B–C: the people the plan's cap refused, and its own sentence.
    cap: z.object({ count: z.number(), sentence: z.string(), pointer: z.string() }).nullable(),
    candidates: z.array(HikCandidateSchema),
    // The run's own `NO_LEVEL_LINE` with a `{name}` slot, for a department the
    // last run found without a level (amendment I).
    no_level_line: z.string(),
    // The PUT alone answers it — «did anything actually move».
    changed: z.boolean().optional(),
});
export type HikState = z.infer<typeof HikStateSchema>;

/**
 * The portal's live departments for the pickers. `level_id` is the level the
 * portal carries on the department (amendment I: the ERP never grants or picks
 * a level); `level_known` false means the list did not say whether it has one.
 */
export const HikCatalogSchema = z.object({
    departments: z.array(
        z.object({
            id: z.string(),
            name: z.string(),
            level_known: z.boolean(),
            level_id: z.string().nullable(),
            level_name: z.string().nullable(),
        }),
    ),
});
export type HikCatalog = z.infer<typeof HikCatalogSchema>;

/** «Що буде зроблено»: the dry run's report and one line per act. */
export const HikPreviewSchema = z.object({
    report: HikReportSchema,
    acts: z.array(
        z.object({
            op: z.string(),
            code: z.string(),
            worker_id: z.number().nullable(),
            line: z.string(),
        }),
    ),
});
export type HikPreview = z.infer<typeof HikPreviewSchema>;

export const HikSyncAnswerSchema = z.object({ started: z.boolean(), message: z.string() });
export type HikSyncAnswer = z.infer<typeof HikSyncAnswerSchema>;

export const HikRowAnswerSchema = z.object({
    id: z.number(),
    worker_id: z.number().nullable(),
    status: z.string(),
    code: z.string().nullable(),
    person_id: z.string().nullable(),
});
export type HikRowAnswer = z.infer<typeof HikRowAnswerSchema>;

/** «Повторити всіх»: how many went back into the run, and who could not, with why. */
export const HikRetryAllSchema = z.object({
    retried: z.number(),
    refused: z.array(z.object({ id: z.number(), name: z.string(), reason: z.string() })),
});
export type HikRetryAll = z.infer<typeof HikRetryAllSchema>;

/** What «Зберегти» on the card sends: the switch and the two department picks — never a level. */
export interface HikSettingsChange {
    enabled: boolean;
    department_id: string | null;
    department_name: string | null;
    archive_department_id: string | null;
    archive_department_name: string | null;
}

/**
 * GET /director/backup («И-1», the programmer's card). `last` is what the
 * job remembered of its last run, scheduled or pressed, good or failed;
 * `running` the run that holds the lock now. Both null when Redis holds
 * nothing — a restart, or no run since the deploy. `schedule` and the two
 * keep numbers are the job's own constants (`services/backup_job.py`).
 * `key_set` says whether BACKUP_ENCRYPTION_KEY is there — never the key.
 */
export const BackupRunSchema = z.object({
    at: z.string(),
    ok: z.boolean(),
    size_bytes: z.number().nullable(),
    verify_note: z.string().nullable(),
    link: z.string().nullable(),
    started_by: z.string().nullable(),
    error: z.string().nullable(),
    // «И-13»: the copy Drive did not take waits on the server. Optional: a
    // record written before the change has neither.
    kept: z.boolean().optional(),
    next_try_at: z.string().nullable().optional(),
});
export type BackupRun = z.infer<typeof BackupRunSchema>;

/**
 * A sealed copy that waits in the server's spool for Drive («И-13», P-170
 * D10): read from the volume at request time, oldest first.
 */
export const KeptBackupSchema = z.object({
    name: z.string(),
    made_at: z.string().nullable(),
    size_bytes: z.number(),
    reason: z.string().nullable(),
    next_try_at: z.string().nullable(),
});
export type KeptBackup = z.infer<typeof KeptBackupSchema>;

/**
 * Which Google identity the uploads use («И-7a», `gdrive_service.identity`):
 * the service account with its address and the first eight characters of its
 * key id, the legacy personal token, or nothing. Read from the mounted file,
 * never from Google. A service-account file that does not parse comes back
 * with both fields null.
 */
export const DriveIdentitySchema = z.object({
    kind: z.enum(['service_account', 'oauth_token', 'none']),
    email: z.string().nullable(),
    key_id: z.string().nullable(),
});
export type DriveIdentity = z.infer<typeof DriveIdentitySchema>;

/**
 * The password vault's sealed copy as the minute pulse sees it («И-5a-fix-2»,
 * `heartbeat.vault_copy_state`): `not_configured` before the owner's step
 * «Ш-15» (no key yet, no sidecar), `down` for a missed night, `ok` with its
 * time. The words are the backend's, shown as they are. Null where no vault
 * is watched (a laptop, the tests).
 */
export const VaultCopyStateSchema = z.object({
    state: z.enum(['ok', 'not_configured', 'down']),
    words: z.string(),
});
export type VaultCopyState = z.infer<typeof VaultCopyStateSchema>;

export const BackupStateSchema = z.object({
    running: z.object({ since: z.string(), by: z.string().nullable() }).nullable(),
    last: BackupRunSchema.nullable(),
    schedule: z.array(z.string()),
    keep_days: z.number(),
    keep_minimum: z.number(),
    key_set: z.boolean(),
    drive: DriveIdentitySchema,
    vault_copy: VaultCopyStateSchema.nullable(),
    // Optional: an older backend does not send it, and the card then draws no line.
    kept: z.array(KeptBackupSchema).optional(),
});
export type BackupState = z.infer<typeof BackupStateSchema>;

/** POST /director/backup/download: the sealed copy waits under this token. */
export const SealedBackupSchema = z.object({
    token: z.string(),
    file_name: z.string(),
});
export type SealedBackup = z.infer<typeof SealedBackupSchema>;

// The nginx /api/ block allows 300 s; the dump of the whole plant runs inside it.
const BACKUP_SEAL_TIMEOUT_MS = 300_000;

/** Characters a file name may not carry on the office's Windows machines. */
const NOT_IN_A_FILE_NAME = /[\\/:*?"<>|]/g;

/**
 * The surname a pay sheet's file is named by — the first word of the full name
 * («Прізвище Ім'я»), as `services/pay_sheet.surname` writes it into the header.
 * `api.download` names the saved file itself, so the two must agree.
 */
export function payFileSurname(fullName: string): string {
    const first = fullName.trim().split(/\s+/)[0] ?? '';
    return first.replace(NOT_IN_A_FILE_NAME, '') || 'Працівник';
}

export const directorApi = {
    /** The last copy, the one being made, the schedule — for the programmer's card. */
    getBackupState: async (): Promise<BackupState> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/director/backup');
        return validateStrict(BackupStateSchema, res.data, 'director/backup');
    },

    /** «Зробити копію зараз»: 202 once the lock is taken; the run goes on in the background. */
    runBackupNow: async (): Promise<void> => {
        await api.post('/api/v1/director/backup/run', {});
    },

    /**
     * «Завантажити копію (.sql.enc)», step one: the server dumps and seals and
     * answers JSON, so every refusal (no key, the door, the bucket, a failed
     * pg_dump) is an `ApiError` with the server's sentence — never a tab of
     * raw JSON. Slow on purpose: the transfer budget, since a dump of the
     * whole plant takes as long as it takes.
     */
    sealBackupCopy: async (): Promise<SealedBackup> => {
        const res = await api.post<{ status: string; data: unknown }>(
            '/api/v1/director/backup/download',
            {},
            { timeoutMs: BACKUP_SEAL_TIMEOUT_MS },
        );
        return validateStrict(SealedBackupSchema, res.data, 'director/backup/download');
    },

    /**
     * Step two: the address of the copy sealed in step one. The browser
     * downloads it itself — the cookie travels with it, and a file of the
     * whole plant is never held in this page's memory as a blob. A function,
     * as `personnelApi.exportUrl`, so nothing is read from the client module
     * at import.
     */
    sealedBackupUrl: (token: string): string =>
        `${API_BASE_URL}/api/v1/director/backup/download/${encodeURIComponent(token)}`,

    /** CPU, memory and disk for the «Система» card, polled every 10 s. */
    getHostLoad: async (): Promise<HostLoad> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/director/host-load');
        return validate(HostLoadSchema, res.data, 'director/host-load');
    },

    /** Every kind's window, who chose it, and what tonight's pass would remove. */
    getRetentionWindows: async (): Promise<RetentionWindows> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/retention-windows',
        );
        return validateStrict(RetentionWindowsSchema, res.data, 'director/retention-windows');
    },

    /** What a window not yet saved would reach now — the number the confirm shows. */
    previewRetentionWindow: async (kind: string, days: number): Promise<RetentionTally> => {
        const query = new URLSearchParams({ kind, days: String(days) });
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/director/retention-windows/preview?${query.toString()}`,
        );
        return validateStrict(RetentionTallySchema, res.data, 'director/retention-windows/preview');
    },

    /** Change the kinds that moved; a kind not named is left where it is. */
    saveRetentionWindows: async (changes: RetentionChange[]): Promise<RetentionWindows> => {
        const res = await api.put<{ status: string; data: unknown }>(
            '/api/v1/director/retention-windows',
            { changes },
        );
        return validateStrict(RetentionWindowsSchema, res.data, 'director/retention-windows PUT');
    },

    /** How a disputed day is settled, in every export and on every payslip. */
    getMergeSettings: async (): Promise<MergeSettings> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/merge-settings',
        );
        return validate(MergeSettingsSchema, res.data, 'director/merge-settings');
    },

    /** Change the hours rule, the order of the reasons, or both; omitted halves stay. */
    saveMergeSettings: async (patch: {
        hours_rule?: HoursRule;
        absence_order?: string[];
    }): Promise<MergeSettings> => {
        const res = await api.put<{ status: string; data: unknown }>(
            '/api/v1/director/merge-settings',
            patch,
        );
        return validate(MergeSettingsSchema, res.data, 'director/merge-settings PUT');
    },

    // --- HIK-CONNECT («ХК-3») ---

    /** The «Hik-Connect» card: settings, keys present, last run, counts, the two lists. */
    getHikState: async (): Promise<HikState> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/director/hik/state');
        return validateStrict(HikStateSchema, res.data, 'director/hik/state');
    },

    /** The switch and the picks; switching on starts a run on the server. */
    saveHikSettings: async (change: HikSettingsChange): Promise<HikState> => {
        const res = await api.put<{ status: string; data: unknown }>(
            '/api/v1/director/hik/settings',
            change,
        );
        return validateStrict(HikStateSchema, res.data, 'director/hik/settings PUT');
    },

    /** «Оновити з Hik»: the portal's departments with their levels, read now. */
    getHikCatalog: async (): Promise<HikCatalog> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/hik/catalog',
        );
        return validateStrict(HikCatalogSchema, res.data, 'director/hik/catalog');
    },

    /** «Що буде зроблено»: the dry run — the portal read, nothing written. */
    getHikPreview: async (): Promise<HikPreview> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/hik/preview',
        );
        return validateStrict(HikPreviewSchema, res.data, 'director/hik/preview');
    },

    /** «Синхронізувати зараз»: one run in the background, or «вже виконується». */
    runHikSync: async (): Promise<HikSyncAnswer> => {
        const res = await api.post<{ status: string; data: unknown }>('/api/v1/director/hik/sync');
        return validateStrict(HikSyncAnswerSchema, res.data, 'director/hik/sync');
    },

    /** «Зв'язати з …»: the stranger in the portal is this worker. */
    linkHikPerson: async (rowId: number, workerId: number): Promise<HikRowAnswer> => {
        const res = await api.post<{ status: string; data: unknown }>(
            `/api/v1/director/hik/persons/${rowId}/link`,
            { worker_id: workerId },
        );
        return validateStrict(HikRowAnswerSchema, res.data, 'director/hik/persons/link');
    },

    /** «Ігнорувати»: a portal person who is nobody's card. */
    ignoreHikPerson: async (rowId: number): Promise<HikRowAnswer> => {
        const res = await api.post<{ status: string; data: unknown }>(
            `/api/v1/director/hik/persons/${rowId}/ignore`,
        );
        return validateStrict(HikRowAnswerSchema, res.data, 'director/hik/persons/ignore');
    },

    /** «Повторити»: the refused person goes into a run that starts now. */
    retryHikPerson: async (rowId: number): Promise<HikRowAnswer> => {
        const res = await api.post<{ status: string; data: unknown }>(
            `/api/v1/director/hik/persons/${rowId}/retry`,
        );
        return validateStrict(HikRowAnswerSchema, res.data, 'director/hik/persons/retry');
    },

    /** «Повторити всіх» under the plan's cap: one request, one run woken («ХК-3b»). */
    retryAllHikPersons: async (ids: number[]): Promise<HikRetryAll> => {
        const res = await api.post<{ status: string; data: unknown }>(
            '/api/v1/director/hik/retry-all',
            { ids },
        );
        return validateStrict(HikRetryAllSchema, res.data, 'director/hik/retry-all');
    },

    // --- ANALYTICS AND DASHBOARDS ---
    // No adminCode in the parameters: the server identifies the user by the HttpOnly cookie.

    /**
     * «Статуси бригадирів» for one day. No date means today; the panel passes
     * the picker's date so «хто здав і коли» follows it instead of the wall
     * clock.
     */
    getLiveShifts: async (dateStr?: string): Promise<ShiftLiveStatus[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/shifts/live',
            dateStr ? { params: { date: dateStr } } : undefined,
        );
        return validateList(ShiftLiveStatusSchema, res.data ?? [], 'director/shifts/live');
    },

    getAnalytics: async (): Promise<DirectorAnalytics> => {
        const res = await api.get<unknown>('/api/v1/director/analytics/prints');
        return validate(DirectorAnalyticsSchema, res, 'director/analytics/prints');
    },

    /**
     * The attendance board for one day.
     *
     * `includeDrafts` is «Показати чернетки» and nothing else. A foreman's marks
     * belong to him until he presses «Зберегти зміну»; the server sends
     * submitted statements only unless this asks otherwise, and what comes back
     * under it is flagged `is_preliminary`.
     */
    getLiveAttendance: async (
        dateStr: string,
        includeDrafts = false,
    ): Promise<LiveAttendanceRow[]> => {
        const res = await api.get<{ status: string; is_empty: boolean; data: unknown }>(
            '/api/v1/director/shifts/live-attendance',
            { params: { date: dateStr, drafts: includeDrafts } },
        );
        return validateList(LiveAttendanceRowSchema, res.data ?? [], 'director/live-attendance');
    },

    getPhasesAnalytics: async (): Promise<PhasePoint[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/analytics/phases',
        );
        return validateList(PhasePointSchema, res.data ?? [], 'director/analytics/phases');
    },

    /** Who made how much on `dateStr`; today when omitted. */
    getWorkerOutput: async (dateStr?: string): Promise<WorkerOutputRow[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/analytics/output',
            dateStr ? { params: { target_date: dateStr } } : undefined,
        );
        return validateList(WorkerOutputRowSchema, res.data ?? [], 'director/analytics/output');
    },

    /** Scrap over a period, by person, item, cause and stage. */
    getQualityAnalytics: async (startDate: string, endDate: string): Promise<QualityAnalytics> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/analytics/quality',
            { params: { start_date: startDate, end_date: endDate } },
        );
        return validate(QualityAnalyticsSchema, res.data, 'director/analytics/quality');
    },

    getDefectReasons: async (includeRetired = false): Promise<DefectReasonRow[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/quality/reasons',
            { params: { include_retired: includeRetired } },
        );
        return validateList(DefectReasonRowSchema, res.data ?? [], 'director/quality/reasons');
    },

    /** The thresholds of the quality signals and the period's signals («АВ-1»). */
    getQualityAlerts: async (startDate: string, endDate: string): Promise<QualityAlerts> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/quality/alerts',
            { params: { start_date: startDate, end_date: endDate } },
        );
        return validate(QualityAlertsSchema, res.data, 'director/quality/alerts');
    },

    /** Store the three thresholds; the answer is what the server now holds. */
    setQualityAlerts: async (settings: QualityAlertThresholds): Promise<QualityAlertSettings> => {
        const res = await api.put<{ status: string; data: unknown }>(
            '/api/v1/director/quality/alerts',
            settings,
        );
        return validate(QualityAlertSettingsSchema, res.data, 'director/quality/alerts PUT');
    },

    createDefectReason: (name: string) =>
        api.post<{ status: string }>('/api/v1/director/quality/reasons', { name }),

    setDefectReasonRetired: (reasonId: number, isRetired: boolean) =>
        api.put<{ status: string }>(`/api/v1/director/quality/reasons/${reasonId}`, {
            is_retired: isRetired,
        }),

    /**
     * Drop a reason out of the dictionary for good.
     *
     * Defects already filed are untouched: `work_logs.defect_reason` holds the
     * text that was chosen, not a reference to this row — same arrangement as
     * a battery's name, and the same reason deleting is safe. `work_logs` in
     * the answer counts the records that keep naming it.
     */
    deleteDefectReason: (reasonId: number) =>
        api.delete<{
            status: string;
            data: { id: number; code: string; work_logs: number };
        }>(`/api/v1/director/quality/reasons/${reasonId}`),

    /**
     * «Перезаписати явку в усіх бригадирів»: the director's mark lands in
     * every shift of the date that already holds the person, else in the
     * actor's own shift («Х-8», 07.10.2026). The old single-mark override left
     * the other foremen's marks standing, and the payroll merge re-opened the
     * argument the director had already settled.
     */
    overrideDayAttendance: (workerId: number, targetDate: string, data: DirectorAttendanceUpdate) =>
        api.put<{ status: string; message: string }>('/api/v1/director/attendance/override-day', {
            worker_id: workerId,
            target_date: targetDate,
            ...data,
        }),

    /**
     * The dossier's «Історія змін явки», newest first: the last 24 hours, or
     * with `day` every change whose `work_date` is that day («Р-27m»).
     */
    getAttendanceHistory: async (
        workerId: number,
        day: string | null = null,
    ): Promise<AttendanceHistoryEntry[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/director/worker/${workerId}/attendance-history`,
            day ? { params: { day } } : undefined,
        );
        return validateList(
            AttendanceHistoryEntrySchema,
            res.data ?? [],
            'director/attendance-history',
        );
    },

    /**
     * «Скинути явку» for one person on a date: every mark dies and a tombstone
     * keeps the panels' auto-inserts from resurrecting it. The worker shows
     * as unmarked in every foreman's panel until someone marks them again.
     */
    resetWorkerAttendance: (
        workerId: number,
        targetDate: string,
        // «Х-9»: the answer to a `day_exported` refusal, as on the override.
        correction?: { confirm_correction: true; reason: string },
    ) =>
        api.post<{ status: string; message: string }>('/api/v1/director/attendance/reset', {
            worker_id: workerId,
            target_date: targetDate,
            ...correction,
        }),

    /** «Скинути явку всім» for a date — MANAGE_SYSTEM only, the server enforces it. */
    resetDayAttendance: (targetDate: string) =>
        api.post<{ status: string; message: string }>('/api/v1/director/attendance/reset-day', {
            target_date: targetDate,
        }),

    /**
     * «Відкликати» a foreman's submitted shift: closed → draft. Supervisor
     * roles may recall any shift; the endpoint lives on the foreman router
     * because it is the same operation the tablet performs on its own shift.
     */
    reopenShift: (shiftId: number) =>
        api.post<{ status: string; detail?: string }>(`/api/v1/foreman/shift/${shiftId}/reopen`),

    /**
     * «Здати за бригадира»: draft → closed for somebody else's shift. Same
     * endpoint the tablet submits with — assert_can_edit_shift lets a
     * supervisor through for any shift, and the server records who submitted
     * for whom and tells the foreman in Telegram.
     */
    // `handed_in` / `left_out` come only for a book that hands in its decided
    // rows alone — a supervisor's («ДФ-3» C2); a foreman's answer has neither.
    closeShift: (shiftId: number) =>
        api.post<{ status: string; detail?: string; handed_in?: number; left_out?: number }>(
            `/api/v1/foreman/shift/${shiftId}/close`,
        ),

    /**
     * `message` names the channel it actually went out on: «надіслано в Telegram»
     * or «відтворено в цеху». Two different things happen behind one endpoint,
     * and the toast should say which of them did.
     */
    broadcast: (text: string, target: 'telegram' | 'audio') =>
        api.post<{ status: string; message: string }>('/api/v1/director/broadcast', {
            text,
            target,
        }),

    getAudioStatus: async (): Promise<AudioCheck[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/audio-status',
        );
        return validateList(AudioCheckSchema, res.data ?? [], 'director/audio-status');
    },

    /**
     * Say one phrase in the shop and report what actually happened.
     *
     * Answers 200 with `status: 'error'` on a failure rather than throwing:
     * the message is the product here, and the caller is a diagnostics panel,
     * not somebody trying to make an announcement.
     */
    testAudio: () => api.post<{ status: string; message: string }>('/api/v1/director/audio-test'),

    getActionLogs: async (): Promise<ActionLog[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/action-logs',
        );
        return validateList(ActionLogSchema, res.data ?? [], 'director/action-logs');
    },

    /** Inclusive Kyiv days; an empty end is left open. */
    getActionLogsForPeriod: async (from: string, to: string): Promise<ActionLogPeriod> => {
        const params: Record<string, string> = {};
        if (from) params.date_from = from;
        if (to) params.date_to = to;
        const res = await api.get<unknown>('/api/v1/director/action-logs', { params });
        const page = validate(ActionLogPeriodSchema, res, 'director/action-logs period');
        return {
            rows: validateList(ActionLogSchema, page.data ?? [], 'director/action-logs period'),
            total: page.total,
            firstAt: page.first_at ?? null,
        };
    },

    /**
     * «Excel за період»: both days required; the password lines leave without
     * their text, and the download is a line in the journal itself.
     */
    downloadActionLogs: (from: string, to: string) =>
        api.download('/api/v1/director/action-logs/export.xlsx', `Журнал_дій_${from}_${to}.xlsx`, {
            params: { date_from: from, date_to: to },
        }),

    /** The last payroll runs — «за якими ставками ми платили минулого разу». */
    getSalaryRuns: async (): Promise<SalaryRun[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/salary/runs',
        );
        return validateList(SalaryRunSchema, res.data ?? [], 'director/salary/runs');
    },

    /**
     * The workbook. No rates travel with the request since batch «Д6»: they
     * used to come out of this browser's localStorage, so the same period
     * priced differently depending on which computer pressed the button.
     */
    exportSalary: (startDate: string, endDate: string) =>
        api.download('/api/v1/director/export/salary', `Зарплата_${startDate}_${endDate}.xlsx`, {
            params: { start_date: startDate, end_date: endDate },
        }),

    /**
     * «Ж-6»: one person's pay over a period, a line per worked day — the
     * workbook's own door (`export_salary`), at most 92 days (413 past that,
     * its sentence in `error.message`).
     */
    exportWorkerSalary: (workerId: number, fullName: string, startDate: string, endDate: string) =>
        api.download(
            `/api/v1/director/export/salary/worker/${String(workerId)}`,
            `Зарплата_${payFileSurname(fullName)}_${startDate}_${endDate}.xlsx`,
            { params: { start_date: startDate, end_date: endDate } },
        ),

    /** The card «Ставки зарплати» («Щ»): every rate and the personal ones in force. */
    getPayRates: async (): Promise<PayRatesList> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/director/pay-rates');
        return validate(PayRatesListSchema, res.data, 'director/pay-rates');
    },

    createPayRate: (label: string, amount: number, validFrom: string) =>
        api.post<{ status: string; data: { id: number; label: string } }>(
            '/api/v1/director/pay-rates',
            { label, amount, valid_from: validFrom },
        ),

    renamePayRate: (id: number, label: string) =>
        api.patch<{ status: string }>(`/api/v1/director/pay-rates/${id}`, { label }),

    /** A new amount from a date; a not-started entry on that date is replaced. */
    setPayRateAmount: (id: number, amount: number, validFrom: string) =>
        api.post<{ status: string }>(`/api/v1/director/pay-rates/${id}/amounts`, {
            amount,
            valid_from: validFrom,
        }),

    /** Withdraw an amount that has not started yet. */
    withdrawPayRateAmount: (id: number, validFrom: string) =>
        api.delete<{ status: string }>(`/api/v1/director/pay-rates/${id}/amounts/${validFrom}`),

    retirePayRate: (id: number) =>
        api.post<{ status: string }>(`/api/v1/director/pay-rates/${id}/retire`),

    restorePayRate: (id: number) =>
        api.post<{ status: string }>(`/api/v1/director/pay-rates/${id}/restore`),

    makeDefaultPayRate: (id: number) =>
        api.post<{ status: string }>(`/api/v1/director/pay-rates/${id}/make-default`),

    /** Which weekdays upload to Drive, and whether today is being skipped. */
    getExportSettings: async (): Promise<ExportUploadSettings> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/export-settings',
        );
        return validate(ExportUploadSettingsSchema, res.data, 'director/export-settings');
    },

    /**
     * Change one switch, or the skip, or both. Whatever is omitted is left
     * alone — the panel saves one control at a time, so a browser that has been
     * open all afternoon cannot undo somebody else's change on its way past.
     */
    saveExportSettings: async (patch: {
        days?: Partial<Record<UploadDay, boolean>>;
        /** `false` cancels a pause of any length, which is why there is no third verb. */
        skip_today?: boolean;
        /** 1…14 days from today, inclusive; the server refuses anything else. */
        skip_days?: number;
    }): Promise<ExportUploadSettings> => {
        const res = await api.put<{ status: string; data: unknown }>(
            '/api/v1/director/export-settings',
            patch,
        );
        return validate(ExportUploadSettingsSchema, res.data, 'director/export-settings PUT');
    },

    // --- ON-DEMAND DAY MERGES (no Drive, no status change) ---
    // `final` merges submitted statements only; `preview` folds in drafts and
    // is labelled «проміжна» both in the filename and inside the workbook.

    downloadAttendanceMerge: (dateStr: string, mode: 'final' | 'preview') =>
        api.download(
            '/api/v1/director/export/attendance',
            `${mode === 'preview' ? 'Явка_проміжна' : 'Явка'}_${dateStr}.xlsx`,
            { params: { date: dateStr, mode } },
        ),

    downloadOutputMerge: (dateStr: string, mode: 'final' | 'preview') =>
        api.download(
            '/api/v1/director/export/output',
            `${mode === 'preview' ? 'Виробіток_проміжний' : 'Виробіток'}_${dateStr}.xlsx`,
            { params: { date: dateStr, mode } },
        ),

    /**
     * «Ж-9»: the day's «Явка» of the ticked «Оформлення» lists — one list, or
     * one combined list with an «Оформлення» column. `EXPORT_SALARY` only.
     */
    downloadAttendanceByEmployment: (
        dateStr: string,
        mode: 'final' | 'preview',
        kinds: readonly EmploymentFilter[],
    ) =>
        api.download(
            '/api/v1/director/export/attendance-by-employment',
            `${mode === 'preview' ? 'Явка_проміжна' : 'Явка'}_${dateStr}_${employmentFilePart(kinds)}.xlsx`,
            { params: { date: dateStr, mode, employment: orderedFilters(kinds) } },
        ),

    /** «Ж-9»: the period's «Явка» of the ticked lists, each day by its own kind. */
    downloadDayBookByEmployment: (
        startDate: string,
        endDate: string,
        kinds: readonly EmploymentFilter[],
    ) =>
        api.download(
            '/api/v1/director/export/day-book-by-employment',
            `Явка_${startDate}_${endDate}_${employmentFilePart(kinds)}.xlsx`,
            {
                params: {
                    start_date: startDate,
                    end_date: endDate,
                    employment: orderedFilters(kinds),
                },
            },
        ),

    /**
     * «Ж-6»: «Явка» and «Виробіток» for a period — the one-day merge of handed-in
     * statements, looped over the days, at most 92 (413 past that).
     */
    downloadDayBook: (startDate: string, endDate: string) =>
        api.download(
            '/api/v1/director/export/day-book',
            `Явка_і_виробіток_${startDate}_${endDate}.xlsx`,
            { params: { start_date: startDate, end_date: endDate } },
        ),

    /**
     * The evening merge on demand: flips closed → exported, uploads to Google
     * Drive, and the 17:40 job skips the date. Guarded by a multi-step
     * confirmation in ExportPanel — this is not a download, it changes state.
     */
    runDailyExport: (dateStr: string) =>
        api.post<{ status: string; message: string }>('/api/v1/director/export/run-daily', {
            target_date: dateStr,
        }),

    /**
     * What has already gone to Drive for a date, and whether the day is frozen
     * or waiting for a correction. Until this existed the only record of a
     * day's files was a Telegram message.
     */
    getDayExportState: async (dateStr: string): Promise<DayExportState> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/director/timesheet/${dateStr}/exports`,
        );
        return validate(DayExportStateSchema, res.data, 'director/timesheet-exports');
    },

    /**
     * Unfreeze an exported day so the timesheet can be corrected. MANAGE_SYSTEM
     * only, and the reason goes into the action log verbatim — the figures have
     * already been paid from.
     */
    reopenExportedDay: (dateStr: string, reason: string) =>
        api.post<{ status: string; message: string }>(
            `/api/v1/director/timesheet/${dateStr}/reopen`,
            { reason },
        ),

    // --- BATTERY CATALOGUE ---

    getBatteries: async (): Promise<BatteryConfig[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/director/batteries');
        return validateList(BatteryConfigSchema, res.data ?? [], 'director/batteries');
    },

    /**
     * One card's bill of material, bonuses, old names and usage counts.
     *
     * Not part of `getBatteries`: the catalogue list is read on the print screen
     * and on every foreman's picker, and four more joins per card is what made
     * that list slow before it was rewritten into two queries. This is the
     * per-card answer, fetched when a modal opens.
     */
    /** «Ж-1e»: the notes under the article field — how this name prints. */
    getBatteryTitleFit: async (
        name: string,
        setting: TitleSettingDraft = { break: null, font: null },
        batteryId: number | null = null,
    ): Promise<TitleFit> => {
        // «Ж-1f»: the card's setting as the editor holds it, unsaved.
        const params: Record<string, string | number> = { name };
        if (setting.break !== null) params.break = setting.break;
        if (setting.font !== null) params.font = setting.font;
        // «НЛ-3b»: the saved card's rows, so the spec line is the card's own.
        if (batteryId !== null) params.battery = batteryId;
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/batteries/title-fit',
            { params },
        );
        return validate(TitleFitSchema, res.data, 'director/battery-title-fit');
    },

    getBatteryDetails: async (batteryId: number): Promise<BatteryDetails> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/director/batteries/${batteryId}/details`,
        );
        return validate(BatteryDetailsSchema, res.data, 'director/battery-details');
    },

    /** «КЯ-18»: the card's norms in force today and their history. */
    getBatteryNorms: async (batteryId: number): Promise<BatteryNorms> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/director/batteries/${batteryId}/norms`,
        );
        return validate(BatteryNormsSchema, res.data, 'director/battery-norms');
    },

    /** The units a weight may be given in, for the selector beside the number. */
    getWeightUnits: async (): Promise<WeightUnit[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/weight-units',
        );
        return validateList(WeightUnitSchema, res.data ?? [], 'director/weight-units');
    },

    /** Add one from inside the battery card, without leaving it. */
    createWeightUnit: (code: string) =>
        api.post<{ status: string; data: { id: number; code: string } }>(
            '/api/v1/director/weight-units',
            { code },
        ),

    /**
     * Create a card, and answer with the row that was written.
     *
     * The id is the half the editor needs: a card created with a bill of
     * material — which is every card «Нова ревізія» opens — has to address the
     * two sub-resource PUTs at something, and the answer to this call is the
     * only place that number exists. Narrowed to `id` on purpose; the rest of
     * the row reaches the screen through the catalogue query, which is the one
     * copy every other component is already reading.
     */
    /**
     * Read a catalogue workbook onto the cards, or say what it would do («Ж-3»).
     *
     * `dryRun` is the whole safety of this feature and defaults to true on the
     * server as well: the panel will not offer «Застосувати» until it has a
     * preview, because one call here can create hundreds of cards and «I did
     * not know it would do that» is not a state the catalogue should be
     * reachable from.
     *
     * 10 MB rather than `MAX_UPLOAD_BYTES`'s photo sentence: the route refuses
     * at exactly this size, and a person should learn that before the file
     * crosses factory Wi-Fi rather than after.
     */
    importBatteries: async (file: File, dryRun: boolean): Promise<ImportReport> => {
        const res = await api.upload<{ status: string; data: unknown }>(
            `/api/v1/director/batteries/import?dry_run=${dryRun ? 'true' : 'false'}`,
            file,
            {
                field: 'file',
                maxBytes: 10 * 1024 * 1024,
                tooLarge:
                    'Файл більший за 10 МБ. Видаліть із книги зайві аркуші й картинки або розділіть її на кілька',
            },
        );
        return validate(ImportReportSchema, res.data, 'director/batteries-import');
    },

    createBattery: (payload: BatteryConfigPayload) =>
        api.post<{ status: string; data: { id: number } }>('/api/v1/director/batteries', payload),

    updateBattery: (batteryId: number, payload: BatteryConfigPayload) =>
        api.put<{ status: string }>(`/api/v1/director/batteries/${batteryId}`, payload),

    /**
     * Remove a card, its label lines and its warehouse specification.
     *
     * Output already recorded is untouched: shifts store the battery's NAME,
     * not a reference to this row, so payroll for past shifts is unaffected.
     * The «Архів» switch is the other half of the owner's choice — it hides
     * the model from foremen and keeps everything.
     */
    deleteBattery: (batteryId: number) =>
        api.delete<{
            status: string;
            data: { name: string; label_lines: number; specs: number };
        }>(`/api/v1/director/batteries/${batteryId}`),

    /**
     * Rewrite this card's bill of material from the list the editor holds.
     *
     * Its own door rather than a field on the card's PUT (A1). The card payload
     * has one meaning for an omitted value; this list has the opposite one — a
     * line left out here is a line deleted — and one payload carrying both
     * rules cannot be read correctly from the client side.
     *
     * **Nothing is deducted from the warehouse by any of this.** The rows are
     * stored and shown; the per-warehouse write-off is «Ж-4», and the editor
     * says so rather than letting a director assume the stock is moving.
     */
    replaceBatteryComponents: async (
        batteryId: number,
        components: BatteryComponentInput[],
    ): Promise<BatteryComponent[]> => {
        const res = await api.put<{ status: string; data: unknown }>(
            `/api/v1/director/batteries/${batteryId}/components`,
            { components },
        );
        return validateList(BatteryComponentSchema, res.data ?? [], 'director/battery-components');
    },

    /**
     * Correct a typo in an article — the one door out of its immutability.
     *
     * `confirmName` is the CURRENT article retyped, and the server demands it
     * only when there is output to lose (A12): making somebody copy 24
     * characters to fix a typo on a card nothing was ever built under is
     * heavier than the typo, and a confirmation people learn to click through
     * is not a confirmation. The dialog decides from the same `usage` counts
     * this answer's `work_log_shifts` carries back.
     *
     * **Past output does not move.** It stays under the old name, because that
     * is what the foreman submitted and what payroll was computed from — so the
     * reports legitimately carry two names for one product for a while, and
     * `renames` in `/details` is what can say they are the same product.
     */
    renameBattery: (batteryId: number, newName: string, confirmName: string | null) =>
        api.post<{
            status: string;
            data: {
                old_name: string;
                new_name: string;
                specs_repointed: number;
                work_log_shifts: number;
            };
        }>(`/api/v1/director/batteries/${batteryId}/rename`, {
            new_name: newName,
            confirm_name: confirmName,
        }),

    // --- THE DICTIONARIES AN ARTICLE IS BUILT FROM ---
    // Two of the five fields of «PRO-6S3P-21700-EVE50E-01» are rows in these
    // tables rather than characters somebody typed, which is the point of them.

    /**
     * The cell directory. Retired cells only when the screen asks for them.
     *
     * The constructor's picker reads this same list, and a cell the plant
     * stopped buying is a wrong article waiting in a dropdown — so it is left
     * out by default. «Довідник елементів» asks for them explicitly, because
     * retirement is reversible and the row has to be reachable to be reversed.
     */
    getCells: async (includeRetired = false): Promise<BatteryCell[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/director/cells', {
            params: { include_retired: includeRetired },
        });
        return validateList(BatteryCellSchema, res.data ?? [], 'director/cells');
    },

    createCell: (payload: BatteryCellPayload) =>
        api.post<{ status: string; data: BatteryCell }>('/api/v1/director/cells', payload),

    /**
     * Edit a cell — everything except its code, which is inside every article
     * built on it. A changed code is refused with a sentence rather than
     * ignored: a director who typed a new one is trying to do something.
     */
    updateCell: (cellId: number, payload: BatteryCellPayload) =>
        api.put<{ status: string; data: BatteryCell }>(`/api/v1/director/cells/${cellId}`, payload),

    /**
     * Take a cell out of the constructor, or put it back.
     *
     * Nothing that already exists moves: cards built on this cell keep their
     * article, keep printing and keep counting, because the code is inside
     * their name. That is what makes retirement — and not deletion — the answer
     * for a cell the plant has stopped buying.
     */
    setCellActive: (cellId: number, isActive: boolean) =>
        api.put<{ status: string; data: BatteryCell }>(`/api/v1/director/cells/${cellId}/active`, {
            is_active: isActive,
        }),

    /**
     * Drop a cell out of the dictionary outright — for a code typed wrong on
     * Monday and noticed on Tuesday, and for nothing else. A cell any card is
     * built on comes back 409 naming the way out («виведіть його з ужитку»).
     */
    deleteCell: (cellId: number) =>
        api.delete<{ status: string; data: { id: number; code: string } }>(
            `/api/v1/director/cells/${cellId}`,
        ),

    getCellManufacturers: async (): Promise<CellManufacturer[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/cell-manufacturers',
        );
        return validateList(CellManufacturerSchema, res.data ?? [], 'director/cell-manufacturers');
    },

    /**
     * Add a maker from inside the cell form, without leaving it — «Molicel» is
     * the one that prompted it. The name only: the code is transliterated on
     * the server. A retired maker typed again is revived rather than refused,
     * like `createWeightUnit`.
     */
    createCellManufacturer: (name: string) =>
        api.post<{ status: string; data: CellManufacturer }>(
            '/api/v1/director/cell-manufacturers',
            { name },
        ),

    /** The kinds a warehouse material can be, in the warehouse's own order. */
    getMaterialKinds: async (): Promise<MaterialKind[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/material-kinds',
        );
        return validateList(MaterialKindSchema, res.data ?? [], 'director/material-kinds');
    },

    /**
     * An eighth kind, the day somebody fits a part nobody here has seen.
     *
     * Behind MANAGE_WAREHOUSE rather than MANAGE_SYSTEM (A4): this is the same
     * object class as the materials it classifies, so the storekeeper who
     * writes a material may name what kind it is without a deploy.
     */
    createMaterialKind: (labelUk: string) =>
        api.post<{ status: string; data: MaterialKind }>('/api/v1/director/material-kinds', {
            label_uk: labelUk,
        }),

    // --- WAREHOUSE 2.0 AND BILLS OF MATERIAL (WMS) ---

    getMaterials: async (): Promise<Material[]> => {
        const rawData = await api.get<unknown>('/api/v1/director/materials');
        return validateList(MaterialSchema, rawData, 'director/materials');
    },

    /**
     * Add a material to the shelf.
     *
     * `kind` is a `material_kinds.code` or null for «вид не вказано», which is
     * what every material the plant already holds is: the dictionary arrived
     * with «Ж-1» and nothing guessed a kind for the rows that predate it.
     */
    createMaterial: (name: string, unit: string, initialStock: number, kind: string | null) =>
        api.post<{ status: string; data: { id: number } }>('/api/v1/director/materials', {
            name,
            unit,
            initial_stock: initialStock,
            kind,
        }),

    /**
     * Read a product page for the create form («Ж-4d»): its name, description
     * and a preview of its photo. Prices are never read. Every refusal — a
     * link that is not a web address, an address inside the network, a page
     * too large, a site that did not answer — is the server's own Ukrainian
     * sentence on the error.
     */
    fetchMaterialInfo: async (url: string): Promise<MaterialPageInfo> => {
        const raw = await api.post<{ data: unknown }>(
            '/api/v1/director/materials/fetch-info',
            { url },
            { timeoutMs: SITE_FETCH_TIMEOUT_MS },
        );
        return MaterialPageInfoSchema.parse(raw.data);
    },

    /**
     * Store the photo at `url` on a material, the way an upload stores one —
     * fetched again on the server, re-encoded, journaled. Called after the
     * material exists, and only when the person kept «Зберегти фото з сайту».
     */
    photoFromUrl: (materialId: number, url: string) =>
        api
            .post<unknown>(
                `/api/v1/director/materials/${materialId}/photo-from-url`,
                { url },
                { timeoutMs: SITE_FETCH_TIMEOUT_MS },
            )
            .then((data) => UploadResultSchema.parse(data)),

    /**
     * Rename a material, change its unit, or change what kind of part it is.
     *
     * `kind` is sent on every call, null included, and has no default: the
     * route reads an ABSENT field as «leave it alone» and an explicit null as
     * «clear it», so a default of null here would erase the kind from any
     * caller that had not been updated, and a default that omitted the key
     * would make «Без виду» impossible to choose. Every caller decides.
     */
    updateMaterial: (materialId: number, name: string, unit: string, kind: string | null) =>
        api.put<{ status: string }>(`/api/v1/director/materials/${materialId}`, {
            name,
            unit,
            kind,
        }),

    /**
     * «Прихід», «Видати», «Повернення» on one warehouse («Ж-4a»).
     *
     * `amount` is how much, always positive — the type says which way it
     * moves. `counterpartyId` is who took it (an issue, optional; a person
     * with Telegram gets the confirmation request) or who brought it back (a
     * return, required — the server answers 422 «Вкажіть, хто повертає»).
     * `orderId` is «До замовлення» («У-6»), receipts only.
     */
    addTransaction: (movement: {
        materialId: number;
        amount: number;
        type: StockMovement;
        warehouseId: number;
        comment: string;
        counterpartyId?: number | undefined;
        orderId?: number | undefined;
    }) =>
        api.post('/api/v1/director/transaction', {
            material_id: movement.materialId,
            amount: movement.amount,
            tx_type: movement.type,
            warehouse_id: movement.warehouseId,
            comment: movement.comment,
            counterparty_id: movement.counterpartyId,
            order_id: movement.orderId,
        }),

    /** «Перемістити»: both shelves or neither; the source's balance test refuses. */
    addTransfer: (transfer: {
        materialId: number;
        fromWarehouseId: number;
        toWarehouseId: number;
        amount: number;
        comment?: string | undefined;
    }) =>
        api.post('/api/v1/director/transfer', {
            material_id: transfer.materialId,
            from_warehouse_id: transfer.fromWarehouseId,
            to_warehouse_id: transfer.toWarehouseId,
            amount: transfer.amount,
            comment: transfer.comment || undefined,
        }),

    getWarehouses: async (): Promise<Warehouse[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/director/warehouses');
        return validateList(WarehouseSchema, res.data ?? [], 'director/warehouses');
    },

    createWarehouse: (name: string, keeperWorkerId: number | null) =>
        api.post<{ status: string; data: unknown }>('/api/v1/director/warehouses', {
            name,
            keeper_worker_id: keeperWorkerId,
        }),

    /**
     * Only the fields given change: the server reads an absent field as
     * «leave it», so a rename never touches the keeper and «Вимкнути» never
     * touches the name.
     */
    updateWarehouse: (
        warehouseId: number,
        patch: {
            name?: string;
            keeper_worker_id?: number | null;
            is_active?: boolean;
            is_default?: boolean;
        },
    ) =>
        api.put<{ status: string; data: unknown }>(
            `/api/v1/director/warehouses/${warehouseId}`,
            patch,
        ),

    getWarehousePeople: async (): Promise<WarehousePerson[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/warehouse/people',
        );
        return validateList(WarehousePersonSchema, res.data ?? [], 'director/warehouse/people');
    },

    /** «Рухи»: newest first; two weeks when no days are given, 92 at most (413). */
    getWarehouseMoves: async (filters: {
        warehouseId: number | null;
        materialId: number | null;
        txType: string | null;
        dateFrom: string;
        dateTo: string;
    }): Promise<WarehouseHistory> => {
        const params: Record<string, string | number> = {};
        if (filters.warehouseId !== null) params.warehouse_id = filters.warehouseId;
        if (filters.materialId !== null) params.material_id = filters.materialId;
        if (filters.txType) params.tx_type = filters.txType;
        if (filters.dateFrom) params.date_from = filters.dateFrom;
        if (filters.dateTo) params.date_to = filters.dateTo;
        const res = await api.get<unknown>('/api/v1/director/warehouse/transactions', {
            params,
        });
        const page = validateStrict(WarehouseHistorySchema, res, 'director/warehouse/transactions');
        return {
            dateFrom: page.date_from,
            dateTo: page.date_to,
            total: page.total,
            rows: validateList(WarehouseMoveSchema, page.rows, 'director/warehouse/transactions'),
        };
    },

    /** «Excel за період»: «Залишки» and «Рухи» of the period in one file. */
    downloadWarehouse: (from: string, to: string, warehouseId: number | null) =>
        api.download('/api/v1/director/export/warehouse.xlsx', `Склад_${from}_${to}.xlsx`, {
            params:
                warehouseId === null
                    ? { date_from: from, date_to: to }
                    : { date_from: from, date_to: to, warehouse_id: warehouseId },
        }),

    /** «До замовлення»: the orders in work, and what each is short of by material id. */
    getArrivalOrders: async (): Promise<ArrivalOrder[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/arrival-orders',
        );
        return validateList(ArrivalOrderSchema, res.data ?? [], 'director/arrival-orders');
    },

    getWarehouseSettings: async (): Promise<WarehouseSettings> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/warehouse-settings',
        );
        return WarehouseSettingsSchema.parse(res.data);
    },

    putWarehouseSettings: async (autoSpendByScan: boolean): Promise<WarehouseSettings> => {
        const res = await api.put<{ status: string; data: unknown }>(
            '/api/v1/director/warehouse-settings',
            { auto_spend_by_scan: autoSpendByScan },
        );
        return WarehouseSettingsSchema.parse(res.data);
    },

    getScanWriteOffs: async (): Promise<ScanWriteOffDay[]> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/scan-write-offs',
        );
        return validateList(ScanWriteOffDaySchema, res.data ?? [], 'director/scan-write-offs');
    },

    getSpecs: async (): Promise<BatterySpec[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/director/specs');
        return validateList(BatterySpecSchema, res.data ?? [], 'director/specs');
    },

    // By the card's id («Ж-4e»): a name is a string a rename changes.
    addSpec: (batteryId: number, materialId: number, quantity: number) =>
        api.post('/api/v1/director/specs', {
            battery_id: batteryId,
            material_id: materialId,
            quantity_per_unit: quantity,
        }),

    // --- PAYMENTS ---

    getPaymentsMonth: async (month: string): Promise<PaymentsGrid> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/director/payments?month=${month}`,
        );
        return validate(PaymentsGridSchema, res.data, 'director/payments');
    },

    /** «Р-21»: any stretch up to 92 days; the server refuses a longer one by name. */
    getPaymentsPeriod: async (start: string, end: string): Promise<PaymentsGrid> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/director/payments?start=${start}&end=${end}`,
        );
        return validate(PaymentsGridSchema, res.data, 'director/payments');
    },

    getWorkerPayments: async (workerId: number, month: string): Promise<WorkerPayments> => {
        const res = await api.get<{ status: string; data: unknown }>(
            `/api/v1/director/payments/worker/${workerId}?month=${month}`,
        );
        return validate(WorkerPaymentsSchema, res.data, 'director/payments/worker');
    },

    /**
     * Settle the named days.
     *
     * Dates, and nothing else — no amounts and, since «Щ», no rates: the
     * server prices every day at the rate in force that day, so a screen
     * cannot name its own price. `rateOverride` is the one-off amount for the
     * whole selection (the owner's answer (B)), frozen «вручну».
     */
    payWorkerDays: (
        workerId: number,
        workDates: string[],
        options: { comment?: string; rateOverride?: number } = {},
    ) =>
        api.post<{
            status: string;
            payout_id: number;
            days: number;
            total_amount: number;
            period: string;
            /**
             * «Щ-7»: the days as calendar runs — «03.11–05.11, 10.11.2026».
             * Optional, so a rolled-back server's answer still validates.
             */
            days_phrase?: string;
            /** The receipt's header, derived from its lines («Щ»). */
            rates: string;
        }>(`/api/v1/director/payments/worker/${workerId}`, {
            work_dates: workDates,
            ...(options.rateOverride !== undefined ? { rate_override: options.rateOverride } : {}),
            ...(options.comment ? { comment: options.comment } : {}),
        }),

    /**
     * Cancel one receipt whole; its days go back into the debt. The only
     * undo payments have — there is no per-day un-pay, a wrong receipt is
     * cancelled and the right days are paid again.
     */
    /**
     * «БХ-5»: «Виплати ведуться з» — the date the debt is counted from; null
     * clears it and no screen counts a debt. Journaled «було → стало».
     */
    savePayoutsFrom: async (payoutsFrom: string | null): Promise<PayoutSettings> => {
        const res = await api.put<{ status: string; data: unknown }>(
            '/api/v1/director/payments/settings',
            { payouts_from: payoutsFrom },
        );
        return validate(PayoutSettingsSchema, res.data, 'director/payments/settings');
    },

    voidPayout: (payoutId: number) =>
        api.delete<{
            status: string;
            days: number;
            total_amount: number;
            /** «БХ-5»: a returned day is a debt again; absent from an older server. */
            owed_again?: boolean;
        }>(`/api/v1/director/payments/payout/${payoutId}`),

    // --- WHAT THE SHOP FLOOR ASKED FOR ---

    getWorkerRequests: async (): Promise<WorkerRequestsBoard> => {
        const res = await api.get<{ status: string; data: unknown }>(
            '/api/v1/director/worker-requests',
        );
        return validate(WorkerRequestsBoardSchema, res.data, 'director/worker-requests');
    },

    /**
     * Answer one ask: «Виконано», or «Відхилити» with the reason in words.
     *
     * The comment is optional on the wire and mandatory for a decline — the
     * server refuses one without it, because «відхилено» alone on a phone
     * screen is exactly the notebook this table replaced. Answering moves no
     * money: the payout still happens on this same tab.
     */
    answerWorkerRequest: (requestId: number, action: 'resolve' | 'decline', comment?: string) =>
        api.put<{ status: string; request: unknown }>(
            `/api/v1/director/worker-requests/${requestId}`,
            { action, ...(comment ? { comment } : {}) },
        ),

    /** D8: the reader opened a written request — the author now reads «Прочитано». */
    seeWorkerRequest: (requestId: number) =>
        api.post<{ status: string; request: unknown }>(
            `/api/v1/director/worker-requests/${requestId}/seen`,
        ),

    /** D4: give a written request to another part — a pay question filed as a bug. */
    handOverWorkerRequest: (requestId: number, to: 'bug' | 'pay' | 'other') =>
        api.post<{ status: string; request: unknown }>(
            `/api/v1/director/worker-requests/${requestId}/handover`,
            { to },
        ),
};

/** A file of a request the reader's part covers (D7); the cookie travels with an <img>. */
export const officeRequestFileUrl = (fileId: number): string =>
    `${API_BASE_URL}/api/v1/director/worker-requests/files/${fileId}`;
