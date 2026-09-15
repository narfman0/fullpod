import { useState } from "react";

/** A card image with a text-only fallback (legal posture: never bundle art;
 *  the product must keep working if the image layer is unavailable). */
export function CardImage({
  src,
  name,
  size = "normal",
  className,
}: {
  src?: string;
  name: string;
  size?: "small" | "normal" | "large";
  className?: string;
}) {
  const [failed, setFailed] = useState(false);
  if (!src || failed) {
    return (
      <div className={`card-fallback card-${size} ${className ?? ""}`} title={name}>
        <span>{name}</span>
      </div>
    );
  }
  return (
    <img
      className={`card-img card-${size} ${className ?? ""}`}
      src={src}
      alt={name}
      title={name}
      loading="lazy"
      onError={() => setFailed(true)}
    />
  );
}
