import { configure } from '@testing-library/dom'

// findBy* and waitFor give up after one wall-clock second by default. A screen that is right but late, because the
// machine runs several CI jobs at once, then fails the test that waited for it, a different test on each run. They
// return as soon as the screen is right, so the longer limit costs nothing when the machine is idle and only bounds
// a real hang (the test's own timeout still ends it).
configure({ asyncUtilTimeout: 10_000 })
