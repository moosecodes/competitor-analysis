import { useState } from "react";
import { initials } from "../lib/format";

/** A company's favicon (served by the API from its website, backend/app/favicons.py), or its
 * initials when there's no website or no icon. Decorative: the name is always shown beside it. */
export function CompanyIcon({
  name,
  website,
  className = "",
  imageClassName = "size-5",
}: {
  name: string;
  website?: string | null;
  className?: string;
  imageClassName?: string;
}) {
  const [failed, setFailed] = useState<string | null>(null);
  const showIcon = !!website && failed !== website;
  return (
    <span aria-hidden className={`flex shrink-0 items-center justify-center ${className}`}>
      {showIcon ? (
        <img
          src={`/api/favicon/${encodeURIComponent(website)}`}
          alt=""
          loading="lazy"
          decoding="async"
          onError={() => setFailed(website)}
          className={`${imageClassName} rounded-sm object-contain`}
        />
      ) : (
        initials(name)
      )}
    </span>
  );
}
