// The built-in (i) guide for every page. When a rule changes, change its guide here too.
export interface Guide {
  title: string;
  purpose: string;
  how: string[];
  rules?: string[];
  flow?: { main: string[]; side?: string[]; notes?: string[] };
}

const ATTENDANCE_FLOW = {
  main: ['Scheduled', 'Not in yet', 'Clocked In', 'Present'],
  side: ['Late', 'Incomplete', 'Absent', 'GPS Issue', 'Day Off'],
  notes: [
    'Scheduled: the shift has not started yet.',
    'Not in yet: the shift has started and there is no clock-in yet. At the shift end it becomes Absent.',
    'Late: clocked in more than 10 minutes (or the shift’s own grace) after the start.',
    'Incomplete: clocked in but never clocked out (the clock-out window closes 60 minutes after the end).',
    'GPS Issue: a punch was outside every attendance location and has not been reviewed yet.',
  ],
};

const LEAVE_RULES = [
  'Leave is for Captain, Full-Time and head office staff. PT, JB and Interns cannot request leave, but every barista can use PH days.',
  'Days counted: baristas skip their rostered days off; head office skips weekends and holidays.',
  'PH days: a barista who clocks in on a public or company holiday earns one PH day, usable within 30 days; the oldest is used first.',
  'Approval: store staff → Area Manager. Head office → direct boss (their department leader) → People team. If the boss has no login, that step is skipped.',
  'Approved leave shows as On Leave in attendance and blocks clock-in. If someone works anyway, the punch wins and the day is marked.',
  'To change approved leave, the person sends a correction; approving it replaces the original.',
];

const PAY_RULES = [
  'Paid hours count from the rostered start (arriving early is not paid) to the rostered end, minus breaks.',
  'A Late day is paid from the next whole hour after the start: 08:00 shift, in at 08:15 → paid from 09:00; in at 09:20 → paid from 10:00.',
  'A clock-out after the shift end counts only if a manager approves it on Store Attendance Review, in whole extra hours.',
  'Breaks: FT, Captain and HO get no break up to 5 hours; PT, JB and Intern none up to 4 hours. Longer: one unpaid 1-hour break. 16 hours or more: two breaks.',
  'Every screen, export and report uses this same calculation from the database.',
];

export const GUIDES: Record<string, Guide> = {
  promotions: {
    title: 'Promotions',
    purpose: 'Move a barista up the ladder, or into a head-office role, with approval and a start date.',
    how: ['Propose a promotion: pick the person, the new position (HO role if moving to head office), the start date and a reason.', 'The People team opens Waiting and approves or rejects (a reason is needed to reject).', 'Open any row to see its history.'],
    rules: ['Barista ladder: Intern → PT → JB → FT → Captain. Skipping rungs is fine; moving down is not a promotion.', 'Area Managers can propose for their own people; only the People team decides.', 'One waiting promotion per person.', 'Approval changes the position from the start date. A future date applies by itself at 00:01 WIB on that day.', 'The old position is kept in the position history. Moving into head office clears future store shifts.'],
    flow: { main: ['Waiting', 'approved'], side: ['rejected', 'cancelled'], notes: ['Approved with a future date: shows “Applies on …” until that day.'] },
  },
  contracts: {
    title: 'Contracts & Probation',
    purpose: 'Every person’s current contract and probation, with what is due.',
    how: ['Due lists contracts and probations ending in the next 30 days, or already past with no decision.', 'Manage opens the person: Extend, Make permanent or End the contract; Passed, Extend or End the probation.', 'No contract lists people without one: add their first contract there.'],
    rules: ['Extending or making permanent creates a new contract; the old one is kept as Superseded.', 'End (contract or probation) sets the last working day, which starts offboarding. The login switches off the day after.', 'Only the People team changes contracts; Area Managers can view their people.'],
    flow: { main: ['Active', 'Superseded'], side: ['Ended'], notes: ['Probation: open → Passed, Extended (new end date) or Ended.'] },
  },
  disciplinary: {
    title: 'Disciplinary',
    purpose: 'Verbal warnings and warning letters (SP1 → SP2 → SP3).',
    how: ['Give a warning: pick the person and Letter or Verbal. The form shows which SP it will be before you save.', 'In force lists letters still counting; All letters shows the full record.'],
    rules: ['Each letter counts for 6 months from its issue date.', 'The SP number is automatic: none in force → SP1; SP1 → SP2; SP2 → SP3. While SP3 is in force no further letter can be given: the next step is ending the contract.', 'A new letter replaces the one in force, which becomes “Revoked – replaced by SPn”.', 'After a letter expires the count restarts at SP1.', 'A verbal warning counts for 6 months but does not change the SP count.', 'Only the People team revokes by hand, and only for a letter given in error. The letter it had replaced comes back into force if still within its 6 months.'],
    flow: { main: ['Active', 'Expired'], side: ['Revoked'] },
  },
  assets: {
    title: 'Assets',
    purpose: 'Company equipment and who holds it.',
    how: ['Assets: add items, open one to assign it, take it back (with its condition) or change its status.', 'Requests: approve or reject what staff asked for on their phone. Approving a return asks for the condition.'],
    rules: ['Statuses: Available, Assigned, In repair, Lost, Retired.', 'Only an available item can be assigned or requested.', 'Approving a request moves the item.', 'Anything a leaver still holds keeps their offboarding clearance open.'],
    flow: { main: ['pending', 'approved'], side: ['rejected', 'cancelled'] },
  },
  offboarding: {
    title: 'Offboarding',
    purpose: 'Clear everyone who is leaving.',
    how: ['A last working day (set on Employees, or by ending a contract) puts the person here.', 'After that day the checklist opens: tick Leave settled and Final attendance checked.', 'Sign off clearance once every item is done.'],
    rules: ['Assets returned and Login switched off are checked automatically. The login switches off by itself the day after the last day.', 'Unticking an item reopens a cleared person.'],
    flow: { main: ['Pre-offboarding', 'Offboarding', 'Cleared'] },
  },
  'data-updates': {
    title: 'Data Updates',
    purpose: 'Changes staff made to their own data in My Data, waiting for the People team.',
    how: ['Each row shows old vs new. Approve writes it onto the record; Reject needs a reason the person sees.'],
    rules: ['Each field is decided on its own.', 'A document type uploaded for the first time goes in straight away; only replacements come here.', 'A newer change to the same field replaces the waiting one.'],
    flow: { main: ['pending', 'approved'], side: ['rejected', 'cancelled'] },
  },
  'photo-requests': {
    title: 'Profile Photo Requests',
    purpose: 'Approve a new profile photo, the reference for every clock-in selfie.',
    how: ['Compare the current and the new photo.', 'Approve to make the new one the reference, or reject with a reason.'],
    rules: ['The first profile photo is set directly; changes need approval.'],
    flow: { main: ['pending', 'approved'], side: ['rejected', 'cancelled'] },
  },
  recruitment: {
    title: 'Recruitment',
    purpose: 'Everyone who applied on the public job page, and the job openings shown there.',
    how: ['Copy the apply link and share it (social media, store posters, WhatsApp).', 'Filter by status, job or “near a store” (10 km or less), open an applicant to see the CV and payslip.',
      'Move the applicant through Shortlisted → Interview, or Reject with a reason.', 'To hire, press “Send onboarding form”: the applicant gets their onboarding link through the Outbox.',
      'Job openings tab: add, edit or close openings.'],
    rules: ['Applying needs no login. A CV is required; the payslip is optional.', 'Distance is a straight line from the applicant’s address to the nearest store.',
      'The same email cannot apply twice for the same job while an application is open.', 'Unfinished applications are deleted after 2 days.'],
    flow: { main: ['new', 'shortlisted', 'interview', 'hired'], side: ['rejected'] },
  },
  onboarding: {
    title: 'Onboarding',
    purpose: 'One form for new hires and for existing people whose data is missing.',
    how: ['New hire: name, email, type, position (and HO role or store) and start date, then send the link from the Outbox.',
      'Existing person: pick the person; their current data is filled in for them.', 'When the form comes back, check the data and documents, then Approve or Send back with what to fix.',
      'Approving a new hire: set the first contract and create the login. The password shows once: send it right away by WhatsApp.'],
    rules: ['KTP photo and a 16-digit NIK are required.', 'Approving copies the data into Employees and files the documents.',
      'A new hire gets a first contract (default: 6-month fixed term with 3 months probation).', 'Area managers can send the form to baristas in their stores; only the People team hires.',
      'Only admin and P&T create logins.'],
    flow: { main: ['invited', 'submitted', 'approved'], side: ['sent back', 'cancelled'] },
  },
  'probation-reviews': {
    title: 'Probation Reviews',
    purpose: 'The head-office probation assessment: objectives, manager 360 and new-joiner 360.',
    how: ['A review starts by itself when an HO person gets a contract with a probation.', 'The boss link (sent through the Outbox) sets up to 7 objectives.',
      'Two weeks before probation ends the final review opens: the boss scores each objective, rates 8 points and recommends Pass or Fail; the employee rates 8 points.',
      'Open a review to read everything, then decide on Contracts & Probation (pass, extend or end).', '“Open final review now” opens it early; “Send links again” puts new messages in the Outbox.'],
    rules: ['The boss is the person’s reporting line on the org chart.', 'OKR score = average objective score (1–5) × 20.', 'Ratings use 1 Poor … 5 Excellent.',
      'The employee’s answers are only seen by the People team.'],
    flow: { main: ['objectives', 'final review', 'ready to decide', 'decided'] },
  },
  'contract-docs': {
    title: 'Contract Documents',
    purpose: 'Make contracts from templates and get them signed on the phone.',
    how: ['New contract: pick a template, “Fill from employee” (or type), save as draft.', 'Send: the number is given (PREFIX/0001/YEAR) and the signing link goes to the Outbox.',
      'The person reads it on their phone and signs with a finger, or uploads a signed copy.', 'Signed copy opens the PDF. It is also filed under the person’s documents.',
      'Templates tab (admin / P&T): edit the text, number prefix and last number.'],
    rules: ['Only a draft can be edited; a signed contract cannot be cancelled.', 'Values are printed as typed.', 'The sample templates are for testing only; have your own reviewed before real use.'],
    flow: { main: ['draft', 'sent', 'signed'], side: ['cancelled'] },
  },
  outbox: {
    title: 'Outbox',
    purpose: 'Every message the system would email: onboarding links, probation links and contracts to sign.',
    how: ['“To send now” lists what is due. Use Email app, WhatsApp or Copy link, then Mark sent.', '“Scheduled” shows messages that become due later (for example the final probation review).',
      '“Don’t send” removes a message you no longer need.'],
    rules: ['No email service is connected in this test build, so you send each message yourself.', 'Messages are timed for 08:00–20:00 WIB.',
      'The same message is never queued twice; finishing a form removes its reminders.'],
  },
  labor: {
    title: 'Labor Cost & IPLH',
    purpose: 'How productive each store and barista is, and what the labour costs.',
    how: ['Pick the dates (up to 92 days) and a store, or all your stores.', 'Summary: totals and charts. Stores and Store-days: items, paid hours, IPLH and labour cost. Baristas: attendance counts, leave, hours, IPLH and earnings.',
      'Click a date on Store-days to open that day in the Attendance Report.', 'Excel exports the tab you are on.'],
    rules: ['IPLH = items sold ÷ paid barista hours.', 'A barista’s IPLH = the IPLH of the store-days they worked, weighted by their hours.',
      'Paid hours use the same rules as the Attendance Report (late = paid from the next whole hour; overtime only when approved).',
      'Earnings = paid hours × the position’s hourly wage, plus paid leave days × the leave hours setting (both on Sales Data).',
      'Reports never invent data: fix attendance, leave or sales at the source and the report follows.', 'Practice stores and test people are left out.'],
  },
  payroll: {
    title: 'Monthly Payroll Summary',
    purpose: 'Each barista’s hours and pay for the month, with the store incentive shared out.',
    how: ['Pick the month.', 'Type each store’s incentive and Save.', 'The table shows hours per store, wages, the incentive share and the total. Export to Excel for payroll.'],
    rules: ['A store’s incentive is shared by the hours each barista worked at that store that month; helping at another store earns a share there.',
      'Leave hours don’t count toward the incentive share.', 'Wages use the hourly wage of the position on Sales Data.', 'Only the People team sees this page.'],
  },
  'barista-report': {
    title: 'Barista Report',
    purpose: 'Every active barista with their parent store and that store’s area manager.',
    how: ['Filter by store or area manager, or search.', 'Export to Excel.'],
    rules: ['The area manager is whoever has the store in their scope (Users & Logins).', 'Test people are left out.'],
  },
  'service-record': {
    title: 'Service Record',
    purpose: 'Length of service and time in the current position.',
    how: ['Filter or search, then export to Excel.', 'Bulk upload dates: a CSV with email plus hire_date and/or first_work_day.'],
    rules: ['Service counts from the hire date and never resets.', 'Time in position restarts at every promotion or permanent move to another store.'],
  },
  certificates: {
    title: 'Training & Certificates',
    purpose: 'Certificates and their expiry dates.',
    how: ['Add a certificate with its dates and, optionally, the file.', 'Expiring / expired shows what needs renewing.'],
    rules: ['Expiring means within the next 30 days. These also show on Today under Needs attention.'],
  },
  birthdays: { title: 'Birthdays', purpose: 'Head-office birthdays, this week first.', how: ['Birth dates come from the employee record or My Data.'] },
  'barista-emails': {
    title: 'Barista Emails',
    purpose: 'Every active barista’s email and whether a working login uses it.',
    how: ['Export to Excel to check or share the list.'],
    rules: ['A person is linked to their login by email: the two must match exactly.'],
  },
  headcount: {
    title: 'Headcount & Turnover',
    purpose: 'How many people work here over the last 12 months, who joined and who left.',
    how: ['Hover a bar for the month’s details. Export the monthly table to Excel.'],
    rules: ['Uses hire dates and last working days; test people are excluded.', 'Turnover = leavers ÷ average headcount.'],
  },
  completeness: {
    title: 'Data Completeness',
    purpose: 'How much of each record is filled, per store, per Area Manager and per person.',
    how: ['Start with the lowest store or AM, then open People and click a missing item to fill it.'],
    rules: ['Counted: phone, birth date, NIK, address, emergency contact, bank account, NPWP, both BPJS, hire date, profile photo, contract, KTP document (and department for head office).'],
  },
  'ho-roles': {
    title: 'HO Roles',
    purpose: 'The head-office roles that promotions can target.',
    how: ['Add a role, rename it, or hide it from new promotions.'],
    rules: ['Renaming updates it everywhere: people, position history and promotions.'],
  },
  'm-data': {
    title: 'My Data',
    purpose: 'Keep your own details and documents up to date.',
    how: ['Change a field and tap Send changes. The People team approves each change.', 'Upload documents: one you never uploaded before is saved straight away; replacing one needs approval.'],
  },
  'm-assets': {
    title: 'Assets',
    purpose: 'Company items you hold, and asking to take or return one.',
    how: ['Request an available item, or Return one you hold.', 'Your Area Manager or the People team approves; the item moves then.'],
    flow: { main: ['pending', 'approved'], side: ['rejected', 'cancelled'] },
  },
  'shift-changes': {
    title: 'Shift Changes',
    purpose: 'Swap and cover requests from baristas, waiting for the area manager.',
    how: ['Open a request to see both shifts and the history.', 'Approve sends it to the colleague to accept on their phone. Reject needs a note the barista will see.'],
    rules: [
      'Rule H-1: only shifts from tomorrow onward can be changed.',
      'Swap: both work that day at the same store and trade shifts. Cover: a colleague free that day works the shift; the asker is off.',
      'It can only be approved before the day has passed, and only if neither shift changed since the request.',
      'When the colleague accepts, both schedules change automatically, even in a locked week.',
    ],
    flow: { main: ['Waiting for area manager', 'Waiting for colleague', 'Approved'], side: ['Rejected', 'Declined by colleague', 'Cancelled'], notes: ['The asker can cancel while it waits for the area manager.'] },
  },
  moves: {
    title: 'Manpower Movement',
    purpose: 'Lend a barista to another store for some days, or move them for good.',
    how: ['Move a person: pick them, Temporary or Permanent, the store and the dates.', 'Cancel a temporary move before it ends: shifts from tomorrow go back to the home store.'],
    rules: [
      'Temporary: they show on the other store’s schedule and clock screen for those days, then return by themselves.',
      'Permanent: their home store changes from the start date. Shifts from then on move with them.',
      'Only between stores you look after.',
    ],
    flow: { main: ['Starts soon', 'Away now', 'Returned'], side: ['Cancelled', 'Done'] },
  },
  coverage: {
    title: 'Coverage',
    purpose: 'Is each shop staffed every day, and is each barista’s week sensible?',
    how: ['Store coverage: people and paid hours per store per day; hours with nobody on are shown.', 'Barista coverage: each person’s week, with a check for no day off or more than 48 hours.', 'Click through to the Work Schedule to fix a gap, or lend someone with Manpower Movement.'],
  },
  captains: {
    title: 'Store Captains',
    purpose: 'Who leads each store.',
    how: ['Someone with the Captain position is the captain automatically. Pick a person to override, or “By position” to go back.'],
    rules: ['Picking a captain never changes anyone’s position. Only promotions do.'],
  },
  meeting: {
    title: 'Meeting QR',
    purpose: 'Clock baristas in and out of a meeting that has no shift.',
    how: [
      'Open this page on your phone at the meeting and tap “Start meeting here”.',
      'Baristas scan the code with their phone camera and take the usual selfie. They scan again to clock out.',
      'Keep the page open until everyone has clocked out, then End meeting.',
    ],
    rules: ['Baristas must be within 200 m of where you started, and from one of your stores.', 'The code changes every 30 seconds.', 'Someone with a shift today clocks in with the store code instead.', 'Meeting punches show on attendance like any other.'],
  },
  roster: {
    title: 'Recommended Roster',
    purpose: 'A suggested roster for each day, sized on the store’s own sales by hour.',
    how: [
      'Pick a store, week and day. Change who works each shift or its hours; add or remove shifts. The wage % updates as you go.',
      'Send to work schedule writes the day onto the Work Schedule, where it can still be edited.',
      'Recommended vs Scheduled compares the hours sales call for with the hours rostered, for the week.',
    ],
    rules: [
      'One person for every 8 items sold in an hour (changeable on Sales Data), capped by the wage limit, never nobody.',
      'Shifts of 5–8 hours on site. 8-hour shifts go to full-timers; shorter ones to PT and JB.',
      'Breaks follow the break rule and sit at the quietest hour that doesn’t leave the bar short.',
    ],
  },
  sales: {
    title: 'Sales Data',
    purpose: 'Items and sales per store per hour, used by the Recommended Roster.',
    how: ['Import a CSV with store_code, date, hour, items, revenue.', 'Set the roster rules: items per person, the wage limit and hourly wages.'],
  },
  leave: {
    title: 'Leave',
    purpose: 'Leave requests waiting for you, who is off, every request, and everyone’s balance.',
    how: [
      'Waiting for you: open a request to see the dates, balance, documents and history, then Approve or Reject (a note is required to reject).',
      'Who’s off: approved leave today and in the next 14 days.',
      'All requests and Balances can be filtered by store and exported to Excel.',
    ],
    rules: LEAVE_RULES,
    flow: { main: ['Draft', 'Waiting', 'Approved'], side: ['Rejected', 'Cancelled'], notes: ['Head office: Waiting at Direct boss, then at People team.'] },
  },
  claims: {
    title: 'Claims',
    purpose: 'Money staff spent for the store or company, to be paid back through payroll.',
    how: [
      'Open a claim to see each receipt with its photo.',
      'Untick a receipt to reject it, or lower its amount to approve less. Approve ticked saves the decision.',
      'Send back to store returns it to the person to fix and send again. Reject all needs a note.',
    ],
    rules: [
      'Each claim gets a number (CLM-year-00001). Each claim type can cap the amount per receipt and require a photo.',
      'A claim where no receipt type needs approval is approved as soon as it is sent.',
      'Store claims go to the Area Manager; head office claims go to the direct boss, then the People team.',
      'Approved means owed: payment itself happens in payroll.',
    ],
    flow: { main: ['Draft', 'Waiting', 'Approved'], side: ['Sent back', 'Rejected', 'Cancelled'] },
  },
  'leave-types': {
    title: 'Leave Types',
    purpose: 'The kinds of leave people can request, and their yearly allowance.',
    how: ['Edit a row and press Save. The blank row at the bottom adds a new type.', 'Switch a type off instead of deleting it: past requests keep their type.'],
    rules: LEAVE_RULES,
  },
  'claim-types': {
    title: 'Claim Types',
    purpose: 'The kinds of spending people can claim back.',
    how: ['Set a maximum per receipt, whether a receipt photo is needed, and whether it needs approval.'],
  },
  holidays: {
    title: 'Holidays',
    purpose: 'National and company holidays. They change how leave days are counted and earn baristas PH days.',
    how: ['Sync national holidays pulls Indonesia’s list for the year from a public calendar service. If it fails, add them by hand.', 'Add company holiday for your own days off.'],
  },
  departments: {
    title: 'Departments',
    purpose: 'The head-office tree that decides who is someone’s direct boss.',
    how: ['Add departments, put one inside another with “Part of”, and pick a leader.', 'Put people into departments on the Employees page.'],
    rules: ['A person’s direct boss is the leader of their department. A leader’s own boss is the leader of the department above.'],
  },
  home: {
    title: 'Today',
    purpose: 'What is happening on the floor right now, and what is waiting for you.',
    how: [
      'Pick a store, or leave “All my stores”.',
      'The tiles count today’s rostered people by status. Click a tile to open the Attendance Report for today with that status.',
      '“Waiting for you” lists punches to review and corrections to decide. Click to open the page where you fix them.',
      'The page refreshes itself every minute.',
    ],
    flow: ATTENDANCE_FLOW,
  },
  schedule: {
    title: 'Work Schedule',
    purpose: 'The weekly roster per store. Attendance is always judged against this schedule.',
    how: [
      'Pick the store and week. The header shows each day’s opening hours and the planned window (1 hour before opening to 1 hour after closing).',
      'Click a cell to set a shift template, custom times, a day off, or clear it.',
      '“Copy last week” fills empty cells from the week before.',
      '“Add person” puts someone from another store on this week (e.g. covering).',
      'Lock the week when it is final. A locked week can’t be edited until a manager unlocks it.',
    ],
    rules: [
      'Breaks are not picked by hand: they follow the break rule and move when the hours change.',
      'The person’s recorded position decides the break rule, not the slot.',
      'Changing a shift template changes every cell that uses it.',
    ],
    flow: { main: ['Draft', 'Locked'], side: ['Unlocked'], notes: ['Only managers (AM and above) can lock and unlock.'] },
  },
  clock: {
    title: 'Store Clock In / Out',
    purpose: 'The screen on the store’s counter device. Each person rostered now taps their name and gets a personal code.',
    how: [
      'Pick the store (a store device only sees its own store).',
      'The person taps their name. A personal code and QR appear for 3 minutes.',
      'They scan the QR with their own phone camera (or type the code in the app). Their phone takes GPS and a selfie.',
    ],
    rules: [
      'Clock-in opens 60 minutes before the shift.',
      'Clock-out opens at the shift end and closes 60 minutes after it.',
      'Missed the window or left early? Ask for an Attendance Correction. Nobody edits clock times.',
      'Outside the store’s radius (100 m by default) the punch is flagged “GPS Issue”. Inside another attendance location, it counts there.',
    ],
  },
  attendance: {
    title: 'Attendance Report',
    purpose: 'Everyone’s attendance for a day or a range, with statuses and paid hours.',
    how: [
      'Choose dates, a store and (optionally) a status.',
      'Each row shows the real clock-in and, for Late days, “paid from” beside it.',
      'Export to Excel gives exactly the rows on screen.',
      'Practice stores and test accounts are left out unless you tick “Include practice stores”.',
    ],
    rules: PAY_RULES,
    flow: ATTENDANCE_FLOW,
  },
  review: {
    title: 'Store Attendance Review',
    purpose: 'Punches that need a human look: outside the location, no photo, failed face checks, or a clock-out after the shift end.',
    how: [
      'Open a punch to see the selfie, the map point and the distance.',
      'GPS and photo flags: mark them Reviewed once checked.',
      'Late clock-outs: Approve (hours count to the actual clock-out, in whole hours) or Reject (hours count to the rostered end).',
    ],
    rules: ['The decision is saved on the punch itself, so attendance and payroll read the same answer.'],
    flow: { main: ['flagged', 'reviewed'], side: ['pending', 'approved', 'rejected'], notes: ['Late clock-outs: pending → approved or rejected.'] },
  },
  corrections: {
    title: 'Attendance Corrections',
    purpose: 'Requests from staff to fix a missed or wrong clock time, with photo evidence.',
    how: [
      'Filter by status and store.',
      'Compare the original punches with the requested times and look at the photos.',
      'Approve to apply the corrected times, or Reject with a note the person will see.',
    ],
    rules: [
      'The original punch is always kept. Approving writes the corrected times beside it, and attendance recalculates.',
      'A person can withdraw their correction while it is waiting.',
      'Nobody decides their own correction.',
    ],
    flow: { main: ['waiting', 'approved'], side: ['rejected', 'withdrawn'] },
  },
  stores: {
    title: 'Stores & Locations',
    purpose: 'Stores, their attendance location (map point + radius) and opening hours. Also offices and training rooms.',
    how: [
      'Click a store to edit it. Use “Use my location” while standing in the store to set the map point.',
      'Opening hours are per weekday; tick Closed for days off.',
      'Practice stores are kept out of real reports.',
    ],
    rules: ['A punch outside every location’s radius is flagged “GPS Issue”. Head office punches outside are “Anywhere” and not flagged.'],
  },
  templates: {
    title: 'Shift Templates',
    purpose: 'Named shifts with start, end and late-grace minutes.',
    how: ['Edit a row and save. Add new templates at the bottom.', 'An end time earlier than the start means the shift ends the next day.'],
    rules: ['Changing a template changes every schedule cell that uses it.', 'Break count comes from the break rule; the template sets the length of each break.'],
  },
  employees: {
    title: 'Employees',
    purpose: 'The people directory: position, home store, dates, statutory numbers and documents.',
    how: ['Search or filter, click a person to edit, or add a new one.', 'The email must equal their login email; that is how a login is linked to a person.', 'Bulk import numbers: a CSV with email plus any of npwp, bpjs_kes, bpjs_tk, nik, bank_name, bank_account, birth_date, hire_date, first_work_day.', 'Upload documents (KTP, KK, NPWP card…) inside a person.'],
    rules: ['Changing a position keeps the old one in the position history. For a promotion with approval and a start date, use Promotions.', 'Setting a last working day starts offboarding.', 'A leaver’s login is switched off automatically the day after their last working day.'],
  },
  users: {
    title: 'Users & Logins',
    purpose: 'Create, edit, switch off and reset logins, with their People role and store list.',
    how: [
      'Create a login with an email and a starting password (8+ characters). Share the password privately.',
      'Area Managers and store devices only see the stores ticked here.',
      'Switching a login off blocks sign-in immediately.',
    ],
    rules: ['Only an Admin can create or change another Admin.'],
  },
  roles: {
    title: 'Role Access',
    purpose: 'Which pages each People role can open. This controls the menu and the page guard.',
    how: ['Tick or untick, then Save.'],
    rules: ['Data is still limited by the database: an AM only ever sees their own stores, whatever is ticked here.'],
  },
  audit: {
    title: 'Audit Log',
    purpose: 'Who changed what, and when, on every important record.',
    how: ['Filter by record type. Open an entry to see the before and after.'],
  },
  'm-home': {
    title: 'Home',
    purpose: 'Your shift today and the quickest way to clock in.',
    how: ['Tap Clock in when your window is open (60 minutes before your shift).', 'Set your profile photo once; every selfie is checked against it.'],
  },
  'm-clock': {
    title: 'Clock In / Out',
    purpose: 'Clock in or out with the store code, GPS and a selfie.',
    how: [
      'At the store, tap your name on the counter screen and scan the QR with your phone camera (or type the 6-letter code).',
      'Allow location and camera. Take the selfie looking straight at the camera.',
      'Head office: no code needed, clock in anytime.',
    ],
    rules: ['Clock-in opens 60 minutes before your shift. Clock-out opens at the shift end and closes 60 minutes after.', 'Outside the store area, the punch is still saved but will be reviewed.'],
  },
  'm-shift': {
    title: 'My Shift',
    purpose: 'Your week, your store’s roster, and shift changes.',
    how: [
      'Tap Change on a shift from tomorrow on: Swap (trade with a colleague who works that day) or Cover (a free colleague takes it and you are off).',
      'Requests from colleagues show at the top: Accept or Decline. Accepting changes both schedules straight away.',
    ],
    flow: { main: ['Waiting for area manager', 'Waiting for colleague', 'Approved'], side: ['Rejected', 'Declined by colleague', 'Cancelled'] },
  },
  'm-attendance': {
    title: 'My Attendance',
    purpose: 'Your attendance history, and corrections when a time is wrong or missing.',
    how: ['Tap a day, then “Request a correction”. Give the right time, a reason and at least one photo.', 'You can withdraw a correction while it is waiting.'],
    flow: { main: ['waiting', 'approved'], side: ['rejected', 'withdrawn'], notes: ['A rejection always comes with a note from the People team.'] },
  },
  'm-leave': {
    title: 'My Leave',
    purpose: 'Your leave balance and requests.',
    how: [
      'Request leave: pick a type and dates; add a document if needed (e.g. a doctor’s letter). Save a draft or Send.',
      'Tap a request to see where it is, cancel it while it is waiting, or change the dates of approved leave.',
    ],
    rules: LEAVE_RULES,
    flow: { main: ['Draft', 'Waiting', 'Approved'], side: ['Rejected', 'Cancelled'] },
  },
  'm-claims': {
    title: 'My Claims',
    purpose: 'Claim back money you spent for the store or company.',
    how: [
      'New claim: add one receipt per purchase, with the date, amount and a photo of the receipt.',
      'Save a draft to finish later, or Send. If a claim is sent back, open it, fix it and send it again.',
      'Approved amounts are paid through payroll.',
    ],
    flow: { main: ['Draft', 'Waiting', 'Approved'], side: ['Sent back', 'Rejected', 'Cancelled'] },
  },
  'm-approvals': {
    title: 'Approvals',
    purpose: 'Leave and claims waiting for your decision.',
    how: ['Tap a request to see it in full, then approve or reject. Claims can be approved receipt by receipt.'],
  },
  'm-profile': {
    title: 'Profile',
    purpose: 'Your details, profile photo and password.',
    how: ['Your first profile photo is saved straight away.', 'Change photo sends a new one to the People team; it becomes your reference once approved.'],
  },
};
