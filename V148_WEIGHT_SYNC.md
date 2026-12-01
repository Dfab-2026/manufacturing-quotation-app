# V148 — Weight synchronization

Detected positive weight with no source is retained as unverified, not promoted to a printed value. Confirmed drawing weight takes precedence over geometry predictions; manual review is authoritative. Net weight is per finished piece; total net weight is per-piece weight multiplied by order quantity. Purchasing weight remains separate. Single and batch quotation editors expose weight, and history displays saved weight. Single, merged and separate PDFs and Excel include reviewed net weight. Missing weight is not printed as zero.

Verification: frontend regression suite, backend export tests and full backend suite. Live Firebase, browser interaction and full production build are not certified here. Existing .env and database must be retained when upgrading.
