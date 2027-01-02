# Framelee 4.2 administrator guide

Sign in to [the dashboard](https://framelee.com/manage/) with your organizer account. If your own family is open, return to the administrator view. The pilot still allows five households including the original family. Customer billing stays off, including after a plan change. The operator session menu can shorten this browser’s session to at most 15 minutes. Sign out when finished.

## Start with Overview

Check open requests, service health, active photos, paired TVs, pending work and the monthly operating budget. A missing gallery or cost source can leave a total unavailable or partial. Check the affected household or service before acting. Paid accounts and revenue stay at zero until a separate billing release.

## Find the right household

Open **Customers**. Search by household name, ID, number or owner email, or filter by status. Confirm the assigned number and ID before helping a customer. Two households can have the same name. The original household is protected and may have no email login.

The customer record shows plan and grant history, access, storage, queues, TV check-ins and sharing status. It omits private photos, captions, codes and credentials. A matching request in the inbox is a lead. Verify the requester’s identity independently before providing support.

| Situation | What to do | What changes |
| --- | --- | --- |
| Owner cannot sign in | Choose **Help owner sign in**. Confirm identity through a trusted channel. Match the login email and authenticate as administrator. Hand the temporary code only to the verified owner. | The code expires in 15 minutes. Redeeming it replaces the recovery key and ends existing owner web sessions. TVs stay paired. |
| Owner sign-in needs to stop | Choose **Hold sign-in** and confirm the household. Use **Restore sign-in** to lift the hold. | Owner sessions and temporary codes end. Activation, sign-in and recovery are blocked until restored. Saved credentials remain. Staff, incoming photos and TVs continue. The owner signs in again after restoration. |
| One TV needs to stop showing content | Match the name, screen reference and check-in, then choose **Pause this TV**. Use **Resume this TV** to remove the administrator pause. | The pairing remains intact. The next successful refresh applies the change. An offline or older player may keep its last image. Other TVs and the owner’s own display restrictions stay unchanged. |
| Customer needs a different plan | Choose **Manage plan**, verify the household and confirm the grant. | Grants are complimentary. Existing protections, mode, photos and pairings remain intact. |
| A colleague needs context | Add a short private note and review **Activity** for previous changes. | Notes are administrator-only. The activity list records action metadata without note text. Keep phone numbers, credentials, codes and private content out of notes. |

Individual controls apply to paired TVs. Older personalized downloads have no individual pause control. The administrator cannot disconnect a customer’s screen. A household owner can still manage their own devices. A TV with a valid pairing can be waiting for approved content, affected by quiet hours or subject to a separate owner pause. Check those settings before suggesting another pairing.

If a change is unconfirmed, reload the customer or costs and compare the saved state before retrying. A private note draft survives a failed refresh of the same customer. Switching customers or leaving the administrator role clears it.

## Track expenses and enroll customers

**Costs** shows the current and previous UTC months. Use **Refresh Telnyx** only when you want to fetch a provider snapshot. Review assigned and spare numbers and any gaps, then record the actual hosting and service totals when available. Funding a provider balance is separate from spending. See [operating costs](costs.md).

Use **Setup** to review capacity and enroll an approved household. Confirm the number and recipient before issuing or sending an invitation. The dashboard never purchases a line or starts a paid subscription.

## Review system messages

**Messaging** shows the outbound lock, opt-outs, sample texts, a monthly limit and masked delivery activity. Leave the pause on during approval. Saving a limit or changing the pause cannot enable texting in 4.2. **Setup** can still prepare a private link or a draft for your phone. See [system messaging](messaging.md) and [how subscribers opt in](https://framelee.com/sms).

## Protect the service

Check [release and data comparisons](release.md) before deploying and maintain [independent encrypted backups](backup-restore.md). A snapshot on the production volume shares its failure risk. Use the [privacy operations guide](privacy-operations.md) for verified deletion requests or abuse reports.
