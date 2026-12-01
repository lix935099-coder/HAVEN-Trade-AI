import { reviewGuidance } from '../../../lib/tradeReview';

export default function ReviewReason({ code }) {
  const { problem, impact, action } = reviewGuidance(code) ?? reviewGuidance('NOT_COMPUTABLE');
  return (
    <span className="block space-y-1">
      <strong>{problem}</strong>{' '}<code className="break-all text-xs">{code}</code>
      <span className="block">{impact}{action}</span>
    </span>
  );
}
