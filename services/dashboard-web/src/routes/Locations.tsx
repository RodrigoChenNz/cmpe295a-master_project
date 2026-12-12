/* 12 Locations — the store's layout, and which products live where.
 *
 * **The levels are the store's own.** On a new store this screen is the first
 * stop: a manager names the levels (Zone › Aisle › Bay by default, a Floor on
 * top for a bigger store), and until they have, nothing else — locations or
 * products — can be added. Every label on this screen reads those names; none
 * is hard-coded.
 *
 * Products are placed here: a catalogue is usually entered first and then
 * placed, at any level, and a product may be in several places. The page is
 * the selection's header, the locations inside it (to drill in), and the
 * products in it, with "Add products here".
 *
 * **Deleting is the dangerous action.** One zone takes its aisles and bays,
 * and takes every product in them out of them. The
 * confirmation shows the real figures and echoes them back; the server
 * recomputes and refuses if they have moved, so a stale confirmation cannot
 * act on numbers nobody saw.
 */

import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api, ApiError } from '../lib/api';
import {
  isManagerRole, levelCount, levelName, levelPath, plural, withArticle,
} from '../lib/format';
import { useResource } from '../lib/useStream';
import { usePageChrome, useShell, useStreamEvents } from '../components/AppShell';
import {
  Button, CategoryPill, ConfirmModal, EmptyState, ErrorState, Icon, Modal, SearchInput,
  SkeletonRows, Tree,
} from '../components/ui';
import { DEFAULT_LEVELS, LevelsEditor } from '../components/LevelsEditor';
import type { LocationImpact, LocationNode, Product, ProductPlace } from '../lib/types';
import type { TreeNode } from '../components/ui';
import s from './Locations.module.css';

export function Locations() {
  const { user, toast, reloadMeta } = useShell();
  const canEdit = isManagerRole(user.role);
  // Placing products is a catalogue edit, which staff may make.
  const canLink = user.role !== 'viewer';

  const [selected, setSelected] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [treeQ, setTreeQ] = useState('');
  const [busy, setBusy] = useState(false);

  // `addFor === null` legitimately means "add a zone at the top", so the dialog
  // needs its own open flag rather than being inferred from the target.
  const [addVisible, setAddVisible] = useState(false);
  const [addFor, setAddFor] = useState<LocationNode | null>(null);
  const [addName, setAddName] = useState('');
  const [renaming, setRenaming] = useState<LocationNode | null>(null);
  const [renameTo, setRenameTo] = useState('');
  const [deleting, setDeleting] = useState<LocationNode | null>(null);
  const [impact, setImpact] = useState<LocationImpact | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [editingLevels, setEditingLevels] = useState(false);
  const [addingProducts, setAddingProducts] = useState(false);

  const res = useResource(() => api.locations(), []);
  useStreamEvents(['locations', 'labels', 'price', 'products'], res.reload);

  const levels = res.data?.levels ?? [];
  const configured = levels.length > 0;
  const lowest = levels.length;
  /** The level a new child of `node` would be at, or null under the lowest. */
  const childLevel = (node: LocationNode | null): string | null => {
    const depth = node ? node.depth + 1 : 1;
    return depth <= lowest ? levelName(levels, depth) : null;
  };

  usePageChrome({ title: 'Locations' }, []);

  const saveLevels = (names: string[], after: () => void) =>
    run(async () => {
      await api.saveLevels(names);
      reloadMeta();
      after();
    }).catch(() => undefined);

  const tree = res.data?.tree ?? [];

  // Open every zone the first time the tree arrives, so the screen does not
  // land on a column of collapsed rows.
  useEffect(() => {
    if (tree.length && expanded.size === 0) {
      setExpanded(new Set(tree.map((z) => z.location_id)));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tree.length]);

  const byId = useMemo(() => {
    const map = new Map<string, LocationNode>();
    const walk = (ns: LocationNode[]) => ns.forEach((n) => { map.set(n.location_id, n); walk(n.children); });
    walk(tree);
    return map;
  }, [tree]);

  const selectedNode = selected ? byId.get(selected) ?? null : null;

  // Filtering the tree expands everything, because a match three levels down is
  // invisible otherwise.
  const treeNodes: TreeNode[] = useMemo(() => {
    const needle = treeQ.trim().toLowerCase();
    const convert = (n: LocationNode): TreeNode | null => {
      const kids = n.children.map(convert).filter((x): x is TreeNode => x !== null);
      const hit = !needle || n.name.toLowerCase().includes(needle);
      if (!hit && kids.length === 0) return null;
      return {
        id: n.location_id,
        label: n.name,
        // Products in it and everything inside it, each counted once.
        meta: String(n.descendant_products),
        children: kids,
      };
    };
    return tree.map(convert).filter((x): x is TreeNode => x !== null);
  }, [tree, treeQ]);

  useEffect(() => {
    if (treeQ.trim()) setExpanded(new Set(byId.keys()));
  }, [treeQ, byId]);

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setFormError(null);
    try {
      await fn();
      res.reload();
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : 'Something went wrong.');
      throw err;
    } finally {
      setBusy(false);
    }
  };

  const openDelete = async (node: LocationNode) => {
    setDeleting(node);
    setImpact(null);
    setFormError(null);
    try {
      setImpact(await api.locationImpact(node.location_id));
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : 'Could not read what this holds.');
    }
  };

  if (res.error) {
    return (
      <ErrorState
        title="Cannot load the store layout"
        body={res.error}
        actions={<Button onClick={res.reload}>Try again</Button>}
      />
    );
  }
  if (res.loading || !res.data) return <SkeletonRows rows={6} columns={4} />;

  // A new store: the levels come before anything else.
  if (!configured) {
    if (!canEdit) {
      return (
        <EmptyState
          title="This store's layout is not set up yet"
          body="A manager or super admin names the layout's levels — for example Zone › Aisle › Bay — before locations and products can be added. Check back once they have."
        />
      );
    }
    return (
      <section className={`card ${s.setupCard}`}>
        <span className="monoLabel">Step 1 of setting up the store</span>
        <h2 className={s.setupTitle}>How is your store laid out?</h2>
        <p className={s.setupLede}>
          Name the levels of your layout, from the top down. A store on one floor
          is usually <strong>Zone › Aisle › Bay</strong>; a store with several
          floors adds <strong>Floor</strong> above. Call them whatever your staff
          call them. Products can be added once this is saved.
        </p>
        <LevelsEditor
          initial={DEFAULT_LEVELS}
          depthLocked={false}
          busy={busy}
          error={formError}
          saveLabel="Save layout"
          onSave={(names) =>
            saveLevels(names, () =>
              toast(`Layout saved: ${names.join(' › ')}. Add your first ${names[0].toLowerCase()} next.`),
            )
          }
        />
      </section>
    );
  }

  const totals = res.data.totals;
  const childKind = childLevel(selectedNode);
  const topLevel = levelName(levels, 1);
  /** The locations one level inside the selection (the top level for the
   *  whole store), and how many products the selection holds. */
  const inside = selectedNode ? selectedNode.children : tree;
  const productsIn = selectedNode ? selectedNode.descendant_products : totals.products;
  const openNode = (n: LocationNode) => {
    if (n.parent_id) setExpanded((p) => new Set(p).add(n.parent_id!));
    setSelected(n.location_id);
  };

  return (
    <div className={s.layout}>
      {/* ── The tree ───────────────────────────────────────────────────── */}
      <aside className={`card ${s.treeCard}`}>
        <div className={s.treeHead}>
          <h2 className={s.treeTitle}>Store layout</h2>
          {canEdit && (
            <span className={s.treeHeadActions}>
              {/* The levels live beside the tree they shape, not in the page
                  header: they are a property of this layout, edited rarely. */}
              <button
                type="button"
                className={s.treeAction}
                title="Edit levels"
                aria-label="Edit levels"
                onClick={() => { setFormError(null); setEditingLevels(true); }}
              >
                {/* Lucide "settings-2". */}
                <svg
                  viewBox="0 0 24 24"
                  width="16"
                  height="16"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d="M14 17H5" />
                  <path d="M19 7h-9" />
                  <circle cx="17" cy="17" r="3" />
                  <circle cx="7" cy="7" r="3" />
                </svg>
              </button>
              <Button
                size="sm"
                onClick={() => {
                  setAddFor(null);
                  setAddName('');
                  setFormError(null);
                  setAddVisible(true);
                }}
                title={`Add ${withArticle(topLevel.toLowerCase())}`}
              >
                + {topLevel}
              </Button>
            </span>
          )}
        </div>

        <div className={s.treeSearch}>
          <SearchInput
            value={treeQ}
            onChange={setTreeQ}
            placeholder="Search the layout"
            aria-label="Search the layout"
          />
        </div>

        <div className={s.treeBody}>
          <button
            type="button"
            className={s.wholeStore}
            data-active={selected === null || undefined}
            onClick={() => setSelected(null)}
          >
            Whole store
            <span className={s.wholeStoreMeta}>{totals.products}</span>
          </button>

          <Tree
            nodes={treeNodes}
            selectedId={selected}
            onSelect={setSelected}
            expandedIds={expanded}
            onToggleExpand={(id, open) =>
              setExpanded((prev) => {
                const next = new Set(prev);
                open ? next.add(id) : next.delete(id);
                return next;
              })
            }
            emptyMessage={
              treeQ
                ? 'Nothing in the layout matches that.'
                : `No ${levelCount(2, topLevel).slice(2)} yet. Add the first one above.`
            }
            renderActions={
              canEdit
                ? (node) => {
                    const real = byId.get(node.id);
                    if (!real) return null;
                    const kid = childLevel(real);
                    return (
                      <>
                        {kid && (
                          <button
                            type="button"
                            className={s.treeAction}
                            title={`Add ${withArticle(kid.toLowerCase())}`}
                            onClick={() => {
                              setAddFor(real);
                              setAddName('');
                              setFormError(null);
                              setAddVisible(true);
                            }}
                          >
                            +
                          </button>
                        )}
                        <button
                          type="button"
                          className={s.treeAction}
                          title="Rename"
                          onClick={() => {
                            setRenaming(real);
                            setRenameTo(real.name);
                            setFormError(null);
                          }}
                        >
                          ✎
                        </button>
                        <button
                          type="button"
                          className={`${s.treeAction} ${s.treeDelete}`}
                          title="Delete"
                          onClick={() => openDelete(real)}
                        >
                          <Icon.cross />
                        </button>
                      </>
                    );
                  }
                : undefined
            }
          />
        </div>

        <div className={s.treeFoot}>
          <span className={s.treeFootPath} title="The store's levels, top first">
            {levelPath(levels)}
          </span>
          {levels
            .map((l) => levelCount(totals.by_depth[String(l.depth)] ?? 0, l.name))
            .join(' · ')}
        </div>
      </aside>

      {/* ── The selection ──────────────────────────────────────────────── */}
      <div className={s.rightCol}>
        <section className={`card ${s.selHead}`}>
          <div className={s.selText}>
            <span className="monoLabel">{selectedNode ? selectedNode.path : 'Whole store'}</span>
            <h2 className={s.selName}>{selectedNode ? selectedNode.name : 'Whole store'}</h2>
            <span className={s.selSub}>
              {[
                selectedNode ? selectedNode.level_name : null,
                `${productsIn} ${plural(productsIn, 'product')}`,
                childKind ? levelCount(inside.length, childKind) : null,
              ]
                .filter(Boolean)
                .join(' · ')}
            </span>
          </div>

          {canEdit && (
            <div className={s.selActions}>
              {childKind && (
                <Button
                  size="toolbar"
                  variant="ghost"
                  onClick={() => {
                    setAddFor(selectedNode);
                    setAddName('');
                    setFormError(null);
                    setAddVisible(true);
                  }}
                >
                  Add {childKind.toLowerCase()}
                </Button>
              )}
            </div>
          )}
        </section>

        {/* What is inside the selection, to drill into. Not on the lowest
            level, which has nothing inside it. */}
        {childKind && (
          <section className={`card ${s.slotCard}`}>
            <div className={s.productsHead}>
              <div>
                <h3 className={s.productsTitle}>
                  {selectedNode ? `Inside ${selectedNode.name}` : capitalise(levelCount(2, topLevel).slice(2))}
                </h3>
                <p className={s.productsSub}>
                  {inside.length
                    ? `Select one to see its products.`
                    : `No ${levelCount(2, childKind).slice(2)} yet.`}
                </p>
              </div>
            </div>
            {inside.length > 0 && (
              <ul className={s.subList}>
                {inside.map((c) => {
                  const grandKind = childLevel(c);
                  return (
                    <li key={c.location_id}>
                      <button type="button" className={s.subRow} onClick={() => openNode(c)}>
                        <span className={s.subName}>{c.name}</span>
                        <span className={s.subMeta}>
                          {grandKind ? levelCount(c.children.length, grandKind) : ''}
                        </span>
                        <span className={s.subCount}>
                          {c.descendant_products} {plural(c.descendant_products, 'product')}
                        </span>
                        <span className={s.subChevron} aria-hidden="true">›</span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        )}

        <ProductsHere
          node={selectedNode}
          canLink={canLink}
          lowest={lowest}
          lowestName={levelName(levels, lowest)}
          onAdd={() => setAddingProducts(true)}
        />
      </div>

      {addModal()}
      {renameModal()}
      {deleteModal()}
      {levelsModal()}
      {addingProducts && selectedNode && (
        <AddProductsHereModal
          node={selectedNode}
          onClose={() => setAddingProducts(false)}
          onAdded={(n) => {
            setAddingProducts(false);
            toast(`${n} ${plural(n, 'product')} added to ${selectedNode.name}.`);
            res.reload();
            reloadMeta();
          }}
        />
      )}
    </div>
  );

  function levelsModal() {
    if (!editingLevels) return null;
    const hasLocations = Object.values(totals.by_depth).some((n) => n > 0);
    return (
      <Modal
        title="Layout levels"
        subtitle="Renaming is always allowed. Adding or removing a level needs an empty layout."
        width={560}
        onClose={() => { setEditingLevels(false); setFormError(null); }}
      >
        <LevelsEditor
          initial={levels.map((l) => l.name)}
          depthLocked={hasLocations}
          busy={busy}
          error={formError}
          saveLabel="Save levels"
          onCancel={() => { setEditingLevels(false); setFormError(null); }}
          onSave={(names) =>
            saveLevels(names, () => {
              setEditingLevels(false);
              toast(`Levels saved: ${names.join(' › ')}.`);
            })
          }
        />
      </Modal>
    );
  }

  /* The modals are declared as closures so they can read the state above
     without a dozen props each. */

  function addModal() {
    if (!addVisible) return null;
    const kind = childLevel(addFor);
    if (!kind) return null;
    return (
      <Modal
        title={`Add ${withArticle(kind.toLowerCase())}`}
        subtitle={addFor ? `Inside ${addFor.path}` : 'At the top of the store'}
        onClose={() => { setAddVisible(false); setFormError(null); }}
        footer={
          <>
            <Button variant="secondary" onClick={() => setAddVisible(false)}>Cancel</Button>
            <Button
              busy={busy}
              aria-disabled={!addName.trim() || undefined}
              onClick={() =>
                run(async () => {
                  const created = await api.createLocation({
                    parent_id: addFor?.location_id ?? null,
                    name: addName.trim(),
                  });
                  if (addFor) setExpanded((p) => new Set(p).add(addFor.location_id));
                  setSelected(created.location_id);
                  setAddVisible(false);
                  toast(`${addName.trim()} added.`);
                }).catch(() => undefined)
              }
            >
              Add {kind.toLowerCase()}
            </Button>
          </>
        }
      >
        <div className={s.modalBody}>
          <label className={s.fieldLabel} htmlFor="loc-name">Name</label>
          <input
            id="loc-name"
            data-autofocus
            className="field"
            value={addName}
            placeholder={`e.g. ${kind} 1`}
            onChange={(e) => setAddName(e.target.value)}
          />
          <span className={s.fieldHint}>
            Two things in the same place cannot share a name.
          </span>
          {formError && <p className={s.formError} role="alert">{formError}</p>}
        </div>
      </Modal>
    );
  }

  function renameModal() {
    if (!renaming) return null;
    return (
      <Modal
        title={`Rename ${renaming.name}`}
        onClose={() => { setRenaming(null); setFormError(null); }}
        footer={
          <>
            <Button variant="secondary" onClick={() => setRenaming(null)}>Cancel</Button>
            <Button
              busy={busy}
              aria-disabled={!renameTo.trim() || renameTo.trim() === renaming.name || undefined}
              onClick={() =>
                run(async () => {
                  await api.renameLocation(renaming.location_id, renameTo.trim());
                  toast('Renamed.');
                  setRenaming(null);
                }).catch(() => undefined)
              }
            >
              Rename
            </Button>
          </>
        }
      >
        <div className={s.modalBody}>
          <label className={s.fieldLabel} htmlFor="rename-to">Name</label>
          <input
            id="rename-to"
            data-autofocus
            className="field"
            value={renameTo}
            onChange={(e) => setRenameTo(e.target.value)}
          />
          {formError && <p className={s.formError} role="alert">{formError}</p>}
        </div>
      </Modal>
    );
  }

  function deleteModal() {
    if (!deleting) return null;
    return (
      <ConfirmModal
        title={`Delete ${deleting.name}?`}
        confirmLabel={impact ? `Delete ${deleting.name}` : 'Checking…'}
        busy={busy}
        error={formError}
        onClose={() => { setDeleting(null); setImpact(null); setFormError(null); }}
        onConfirm={() => {
          if (!impact) return;
          run(async () => {
            await api.deleteLocation(deleting.location_id, {
              slots: impact.slots,
              labels: impact.labels,
              products: impact.products,
            });
            if (selected === deleting.location_id) setSelected(null);
            toast(`${deleting.name} deleted.`);
            setDeleting(null);
            setImpact(null);
          }).catch(() => undefined);
        }}
        body={
          impact === null ? (
            <p>Working out what this holds…</p>
          ) : (
            <>
              <p>
                {impact.locations > 1 ? (
                  <>
                    This also removes the <strong>{impact.locations - 1}</strong>{' '}
                    {plural(impact.locations - 1, 'location')} inside it.
                  </>
                ) : (
                  'Nothing else is inside it.'
                )}
              </p>
              {impact.products > 0 ? (
                <p>
                  <strong>{impact.products}</strong>{' '}
                  {plural(impact.products, 'product')} in it will be taken out of
                  it. They stay in the catalogue and in any other place they are
                  in, and can be added somewhere else.
                </p>
              ) : (
                <p>No product is in it.</p>
              )}
              <p className={s.confirmNote}>
                These figures are rechecked when you confirm. If somebody changes
                the layout in the meantime, the delete is refused rather than
                acting on numbers you did not see.
              </p>
            </>
          )
        }
      />
    );
  }
}

/** The products placed in the selection or anywhere under it. With the whole
 *  store selected, the ones not in any location yet. A product may be in
 *  several places, so adding it here never takes it out of another. */
function ProductsHere({
  node,
  canLink,
  lowest,
  lowestName,
  onAdd,
}: {
  node: LocationNode | null;
  canLink: boolean;
  /** The lowest level's depth and name ("Bay"): the most exact place. */
  lowest: number;
  lowestName: string;
  onAdd: () => void;
}) {
  const navigate = useNavigate();
  const { toast, reloadMeta } = useShell();
  const location = node ? node.location_id : 'unassigned';
  const res = useResource(
    () => api.products({ location, page_size: 200, sort: 'name' }),
    [location],
  );
  useStreamEvents(['products', 'locations'], res.reload);
  const rows = res.data?.rows ?? [];
  const total = res.data?.total ?? 0;

  const inside = useMemo(() => {
    const ids = new Set<string>();
    const walk = (n: LocationNode) => { ids.add(n.location_id); n.children.forEach(walk); };
    if (node) walk(node);
    return ids;
  }, [node]);

  /** The lowest-level locations inside the selection, for "Choose bay": a
   *  product placed in the aisle itself can be narrowed to one of them. */
  const bays = useMemo(() => {
    const out: LocationNode[] = [];
    const walk = (n: LocationNode) => {
      if (n.depth === lowest) out.push(n);
      n.children.forEach(walk);
    };
    node?.children.forEach(walk);
    return out;
  }, [node, lowest]);

  const moveTo = async (p: Product, bay: LocationNode) => {
    if (!node) return;
    try {
      await api.moveProduct(node.location_id, p.product_id, bay.location_id);
      toast(`${p.name} moved to ${bay.name}.`);
      res.reload();
      reloadMeta();
    } catch (err) {
      toast(err instanceof ApiError ? err.message : 'Could not move it.', 'bad');
    }
  };

  const remove = async (p: Product, place: ProductPlace) => {
    try {
      await api.removeProductFromLocation(place.location_id, p.product_id);
      toast(`${p.name} is no longer in ${place.path}.`);
      res.reload();
      reloadMeta();
    } catch (err) {
      toast(err instanceof ApiError ? err.message : 'Could not take it out.', 'bad');
    }
  };

  return (
    <section className={`card ${s.slotCard}`}>
      <div className={s.productsHead}>
        <div>
          <h3 className={s.productsTitle}>
            {node ? `Products in ${node.name}` : 'Products not in a location'}
          </h3>
          <p className={s.productsSub}>
            {node
              ? `${total} ${plural(total, 'product')}, including everything inside it.`
              : total
                ? 'Select a location on the left, then add products to it.'
                : 'Every product is in a location.'}
          </p>
        </div>
        {node && canLink && (
          <Button size="toolbar" onClick={onAdd}>
            Add products here
          </Button>
        )}
      </div>

      {res.error ? (
        <p className={s.slotEmptyBody}>{res.error}</p>
      ) : res.loading ? (
        <SkeletonRows rows={3} columns={3} />
      ) : rows.length === 0 ? (
        <div className={s.slotEmpty}>
          <p className={s.slotEmptyTitle}>
            {node ? 'No products here yet' : 'Nothing waiting to be placed'}
          </p>
        </div>
      ) : (
        <div className={s.scroller}>
          <table className={s.table}>
            <thead>
              <tr>
                <th className={`${s.th} ${s.thFirst}`}>Product</th>
                <th className={s.th}>SKU</th>
                <th className={s.th}>Category</th>
                <th className={`${s.th} ${s.thLast}`}>{node ? 'Where' : 'Labels'}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((p) => (
                <tr
                  key={p.product_id}
                  className={s.row}
                  data-clickable
                  onClick={() => navigate(`/products/${p.product_id}`)}
                >
                  <td className={`${s.td} ${s.tdFirst}`}>{p.name}</td>
                  <td className={`${s.td} ${s.mono}`}>{p.sku ?? '—'}</td>
                  <td className={s.td}>
                    {p.category ? <CategoryPill category={p.category} /> : <span className={s.none}>—</span>}
                  </td>
                  {node ? (
                    <td className={`${s.td} ${s.tdLast} ${s.whereCell}`}>
                      {p.locations
                        .filter((place) => inside.has(place.location_id))
                        .map((place) => (
                          <div key={place.location_id} className={s.placeLine}>
                            <span>{relativePlace(node, place)}</span>
                            {/* In the selection itself, not one of its bays:
                                offer the bays inside it. */}
                            {canLink && place.location_id === node.location_id && bays.length > 0 && (
                              <select
                                className={`field ${s.chooseBay}`}
                                value=""
                                aria-label={`Choose ${lowestName.toLowerCase()} for ${p.name}`}
                                onClick={(e) => e.stopPropagation()}
                                onChange={(e) => {
                                  const bay = bays.find((b) => b.location_id === e.target.value);
                                  if (bay) moveTo(p, bay);
                                }}
                              >
                                <option value="">Choose {lowestName.toLowerCase()}</option>
                                {bays.map((b) => (
                                  <option key={b.location_id} value={b.location_id}>
                                    {relativePlace(node, { location_id: b.location_id, path: b.path })}
                                  </option>
                                ))}
                              </select>
                            )}
                            {canLink && (
                              <button
                                type="button"
                                className={s.unlinkBtn}
                                title={`Take ${p.name} out of ${place.path}`}
                                onClick={(e) => { e.stopPropagation(); remove(p, place); }}
                              >
                                Remove
                              </button>
                            )}
                          </div>
                        ))}
                    </td>
                  ) : (
                    <td className={`${s.td} ${s.tdLast}`}>
                      {p.label_count
                        ? `${p.label_count} ${plural(p.label_count, 'label')}`
                        : <span className={s.none}>No label yet</span>}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

/** Pick products and put them all in one location. Defaults to the ones in no
 *  location, which is the common case right after a catalogue import. */
function AddProductsHereModal({
  node,
  onClose,
  onAdded,
}: {
  node: LocationNode;
  onClose: () => void;
  onAdded: (count: number) => void;
}) {
  const [q, setQ] = useState('');
  const [onlyUnplaced, setOnlyUnplaced] = useState(true);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const res = useResource(
    () =>
      api.products({
        q: q.trim() || undefined,
        location: onlyUnplaced ? 'unassigned' : undefined,
        page_size: 100,
        sort: 'name',
      }),
    [q, onlyUnplaced],
  );
  const rows = res.data?.rows ?? [];
  const isHere = (p: Product) => p.locations.some((l) => l.location_id === node.location_id);

  const toggle = (id: string) =>
    setPicked((prev) => {
      const next = new Set(prev);
      next.has(id) ? next.delete(id) : next.add(id);
      return next;
    });

  const add = async () => {
    if (picked.size === 0) return;
    setBusy(true);
    setError(null);
    try {
      const result = await api.placeProducts(node.location_id, [...picked]);
      onAdded(result.count);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not add them.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title={`Add products to ${node.name}`}
      subtitle={`${node.path}. A product can be in several places; this adds one.`}
      width={600}
      onClose={onClose}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>Cancel</Button>
          <Button busy={busy} aria-disabled={picked.size === 0 || undefined} onClick={add}>
            {picked.size ? `Add ${picked.size} ${plural(picked.size, 'product')}` : 'Add products'}
          </Button>
        </>
      }
    >
      <div className={s.linkBody}>
        <div className={s.linkTools}>
          <SearchInput
            value={q}
            onChange={setQ}
            placeholder="Search by name, SKU or brand"
            aria-label="Search products"
          />
          <label className={s.linkToggle}>
            <input
              type="checkbox"
              checked={onlyUnplaced}
              onChange={(e) => setOnlyUnplaced(e.target.checked)}
            />
            Only products not in a location yet
          </label>
        </div>

        <div className={s.linkList}>
          {res.loading ? (
            <SkeletonRows rows={4} columns={2} />
          ) : rows.length === 0 ? (
            <p className={s.slotEmptyBody}>
              {onlyUnplaced
                ? 'Every product is in a location already. Untick the box to add one here as well.'
                : 'No product matches that.'}
            </p>
          ) : (
            rows.map((p) => {
              const here = isHere(p);
              return (
                <label key={p.product_id} className={s.linkRow} data-disabled={here || undefined}>
                  <input
                    type="checkbox"
                    disabled={here}
                    checked={here || picked.has(p.product_id)}
                    onChange={() => toggle(p.product_id)}
                  />
                  <span className={s.linkName}>{p.name}</span>
                  <span className={s.linkWhere} title={p.location_paths.join('\n') || undefined}>
                    {here
                      ? 'Already here'
                      : p.location_paths.length
                        ? p.location_paths.length > 1
                          ? `${p.location_paths[0]} +${p.location_paths.length - 1}`
                          : p.location_paths[0]
                        : 'Not in a location'}
                  </span>
                </label>
              );
            })
          )}
        </div>
        {error && <p className={s.formError} role="alert">{error}</p>}
      </div>
    </Modal>
  );
}

/** Where a place is, said from the selection: "Here", or the path below it
 *  ("Bay F2"), since the header already names the selection. */
function relativePlace(node: LocationNode, place: ProductPlace): string {
  if (place.location_id === node.location_id) return 'Here';
  const prefix = `${node.path} › `;
  return place.path.startsWith(prefix) ? place.path.slice(prefix.length) : place.path;
}

function capitalise(word: string): string {
  return word.charAt(0).toUpperCase() + word.slice(1);
}
