import type { PreviewBlock } from "../api/types";
import { Markdown } from "./Markdown";

interface KvItem {
  label?: string;
  value?: string;
}

/**
 * Input-request preview blocks (07 §3.4, 08 §3.6): `text` → markdown, `kv` → definition list,
 * `table` → horizontally scrollable table, `evidence` → quoted grey box marked untrusted.
 */
export function PreviewBlocks({ blocks }: { blocks: PreviewBlock[] }) {
  return (
    <div className="space-y-3">
      {blocks.map((block, i) => (
        <PreviewBlockView key={i} block={block} />
      ))}
    </div>
  );
}

function PreviewBlockView({ block }: { block: PreviewBlock }) {
  switch (block.type) {
    case "text":
      return <Markdown>{block.text ?? ""}</Markdown>;
    case "kv":
      return (
        <dl
          data-block="kv"
          className="grid grid-cols-1 gap-x-4 gap-y-1 rounded-md border border-gray-200 p-3 text-sm sm:grid-cols-[max-content_1fr]"
        >
          {((block.items ?? []) as KvItem[]).map((item, i) => (
            <div key={i} className="contents">
              <dt className="font-medium text-gray-700">{item.label}</dt>
              <dd className="break-words text-gray-950">{item.value}</dd>
            </div>
          ))}
        </dl>
      );
    case "table":
      return (
        <div
          data-block="table"
          className="max-w-full overflow-x-auto rounded-md border border-gray-200"
          tabIndex={0}
          role="region"
          aria-label="Preview table"
        >
          <table className="w-max min-w-full text-left text-sm">
            <thead className="bg-blue-50 text-xs font-semibold text-blue-950">
              <tr>
                {(block.columns ?? []).map((c, i) => (
                  <th key={i} scope="col" className="px-3 py-2 whitespace-nowrap">
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {(block.rows ?? []).map((row, r) => (
                <tr key={r}>
                  {row.map((cell, c) => (
                    <td key={c} className="max-w-xs min-w-16 px-3 py-2 align-top">
                      {cell}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    case "evidence":
      return (
        <figure data-block="evidence" className="rounded-md border border-gray-300 bg-gray-100 p-3">
          <figcaption className="mb-1 text-xs font-semibold text-gray-800">
            From {block.source ?? "unknown source"} (untrusted)
            {block.ref && <span className="ml-1 font-normal text-gray-700">· {block.ref}</span>}
          </figcaption>
          <blockquote className="border-l-4 border-gray-400 pl-3 text-sm whitespace-pre-wrap text-gray-900">
            {block.text}
          </blockquote>
        </figure>
      );
    default:
      return null;
  }
}
