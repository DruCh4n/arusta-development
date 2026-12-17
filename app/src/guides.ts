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
    purpose: 'The people directory: position, home store and dates.',
    how: ['Search or filter, click a person to edit, or add a new one.', 'The email must equal their login email; that is how a login is linked to a person.'],
    rules: ['Changing a position keeps the old one in the position history.', 'A leaver’s login is switched off automatically the day after their last working day.'],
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
    how: ['Your first profile photo is saved straight away. Changing it later needs approval.'],
  },
};
