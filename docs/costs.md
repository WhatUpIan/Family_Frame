# Operating costs

Open **Administrator → Costs** to compare this UTC month with the previous month. The report is private. Opening the dashboard or choosing **Reload costs** reads local records only. The controls do not affect billing, plans, delivery or line assignments.

## Review the numbers

- **Tracked costs** add messaging, line rental, hosting, one-off expenses and processing fees. A partial amount leaves gaps out. An unknown amount can’t be treated as zero.
- **Edit month** sets planning inputs for the selected month only. The suggested defaults are $1.10 per line including recurring fees, $0.005 per MMS part before carrier fees and a $10 monthly budget. Enter hosting and carrier fees when known. An explicit zero means the cost is known to be zero.
- **Household activity** estimates one part per accepted inbound message. A message with several attachments counts once. Web uploads are excluded. An unavailable gallery, missing counter or late start limits coverage. The service cannot determine the actual carrier charge for each home.
- **Refresh Telnyx** reads the current account balance, eligible US two-way MMS lines on the configured profile and account messaging totals. No automatic refresh runs. The balance and messaging totals can include other profiles and outbound usage. Compare them with the provider statement.
- **After renewal** subtracts the estimated full monthly charge for assigned and spare lines from the last balance. The reserve is a warning threshold. A failed check, unmatched assignments or a balance older than 24 hours can leave this figure unavailable.

## Reconcile a statement

Choose the expense month first, then **Record a receipt**. Enter its actual receipt date even if it falls in a different month. A monthly service total replaces that service’s estimate or Telnyx usage amount, including when the entered total is zero. Add extra charges only if excluded from those totals. Top-ups and account credits are tracked separately from operating costs and revenue. **Save month** commits the whole set. A conflicting edit requires a reload.

Provider checks use the existing server configuration and HTTPS GET only. Each check stores aggregate results or a failure status in the registry. The [account balance](https://developers.telnyx.com/docs/voice/webrtc/pricing-and-billing), [profile numbers](https://developers.telnyx.com/api-reference/profiles/list-phone-numbers-associated-with-a-messaging-profile) and [usage summary](https://developers.telnyx.com/api-reference/usage-reports/get-a-usage-summary-by-product) can require different read permissions. Telnyx widens usage windows to UTC hours and omits products without activity. The report verifies those windows and accepts USD only.
