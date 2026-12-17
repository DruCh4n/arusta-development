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

const PAY_RULES = [
  'Paid hours count from the rostered start (arriving early is not paid) to the rostered end, minus breaks.',
  'A Late day is paid from the next whole hour after the start: 08:00 shift, in at 08:15 → paid from 09:00; in at 09:20 → paid from 10:00.',
  'A clock-out after the shift end counts only if a manager approves it on Store Attendance Review, in whole extra hours.',
  'Breaks: FT, Captain and HO get no break up to 5 hours; PT, JB and Intern none up to 4 hours. Longer: one unpaid 1-hour break. 16 hours or more: two breaks.',
  'Every screen, export and report uses this same calculation from the database.',
];

export const GUIDES: Record<string, Guide> = {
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
    purpose: 'Your schedule and your store’s roster for the week.',
    how: ['Use the arrows to change week.'],
  },
  'm-attendance': {
    title: 'My Attendance',
    purpose: 'Your attendance history, and corrections when a time is wrong or missing.',
    how: ['Tap a day, then “Request a correction”. Give the right time, a reason and at least one photo.', 'You can withdraw a correction while it is waiting.'],
    flow: { main: ['waiting', 'approved'], side: ['rejected', 'withdrawn'], notes: ['A rejection always comes with a note from the People team.'] },
  },
  'm-profile': {
    title: 'Profile',
    purpose: 'Your details, profile photo and password.',
    how: ['Your first profile photo is saved straight away. Changing it later needs approval.'],
  },
};
