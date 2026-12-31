# Pilot onboarding checklist

Do these with the customer, in order. Do not start until the owner has approved the pilot.

## Workspace

- [ ] Workspace created and the owner's email verified
- [ ] Legal name, address, VAT number and payment details entered and read back
- [ ] Invoice prefix and next number agreed, so they do not clash with invoices already sent
- [ ] Each team member invited with the right role: owner approves, staff prepares

## Starting data

- [ ] Slab stock counted and entered, remnants included
- [ ] Open jobs chosen for the pilot. Leave the rest in the current system
- [ ] The customer knows which figures GeoCore cannot know for jobs that started elsewhere

## First job together

- [ ] One real kitchen measured in the take-off, and compared with the customer's own calculation
- [ ] Price and VAT checked by the customer before the quote is sent
- [ ] One drawing approved, with evidence recorded
- [ ] One delivery recorded
- [ ] One invoice issued, its PDF checked, and one payment recorded

## Agree before leaving

- [ ] Who to contact when something looks wrong
- [ ] Slab counts are estimates, and the production drawing decides what is cut
- [ ] GeoCore figures do not replace the accounts
- [ ] How to export or delete the workspace's data

## Showing a demonstration

Use a separate workspace with **demo** in its name. `scripts/qa/seed_demo_kitchen.py`
fills it with one finished kitchen, labelled DEMO. The script refuses any other
workspace. The prices in it are made up. The expected results are in
[the worked example](KITCHEN_WORKED_EXAMPLE.md).
