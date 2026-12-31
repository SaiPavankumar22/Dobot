//! Floating windows use physical desktop coordinates, but their configured sizes are logical.

pub type Point = (i32, i32);

// Keep in sync with the fixed logical sizes in tauri.conf.json.
const DOT_SIZE: f64 = 72.0;
const MENU_SIZE: f64 = 310.0;

#[derive(Clone, Copy, Debug)]
pub struct WorkArea {
    pub origin: Point,
    pub size: (i32, i32),
    pub scale: f64,
}

impl WorkArea {
    pub fn px(self, logical: f64) -> i32 {
        (logical * self.scale).round() as i32
    }

    // If the window cannot fit, keep its top-left (and thus its header) accessible.
    fn fit(self, (x, y): Point, (width, height): (i32, i32)) -> Point {
        let (left, top) = self.origin;
        (
            x.clamp(left, left + (self.size.0 - width).max(0)),
            y.clamp(top, top + (self.size.1 - height).max(0)),
        )
    }

    pub fn dot(self, position: Option<Point>) -> Point {
        let side = self.px(DOT_SIZE);
        let target = position.unwrap_or_else(|| {
            (
                self.origin.0 + self.size.0 - side - self.px(60.0),
                self.origin.1 + self.size.1 - side - self.px(96.0),
            )
        });
        self.fit(target, (side, side))
    }

    pub fn menu(self, dot: Point) -> Point {
        let side = self.px(MENU_SIZE);
        let inset = (side - self.px(DOT_SIZE)) / 2;
        self.fit((dot.0 - inset, dot.1 - inset), (side, side))
    }

    pub fn panel(self, dot: Option<Point>, size: (i32, i32)) -> Point {
        let target = match dot {
            // The 50px circle starts 11 logical pixels inside the transparent dot window.
            Some((x, y)) => {
                let inset = self.px(11.0);
                let left = x + inset - size.0;
                let right = x + self.px(DOT_SIZE) - inset;
                // Flip at the left edge rather than covering the dot with the panel.
                let flip = left < self.origin.0 && right + size.0 <= self.origin.0 + self.size.0;
                (if flip { right } else { left }, y + inset)
            }
            None => (
                self.origin.0 + self.size.0 - size.0 - self.px(24.0),
                self.origin.1 + self.size.1 - size.1 - self.px(64.0),
            ),
        };
        self.fit(target, size)
    }
}

/// Choose the smallest correction that puts the entire dot on a single display. The bounding
/// box of all monitors can contain gaps, and each possible destination has its own DPI.
pub fn nearest(areas: impl Iterator<Item = WorkArea>, position: Point) -> Option<WorkArea> {
    areas.min_by_key(|area| {
        let (x, y) = area.dot(Some(position));
        let dx = i128::from(x) - i128::from(position.0);
        let dy = i128::from(y) - i128::from(position.1);
        dx * dx + dy * dy
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const LEFT: WorkArea = WorkArea {
        origin: (-1920, -300),
        size: (1920, 1020),
        scale: 1.5,
    };
    const MAIN: WorkArea = WorkArea {
        origin: (0, 40),
        size: (1600, 860),
        scale: 1.0,
    };

    #[test]
    fn centered_on_scaled_negative_display() {
        assert_eq!(LEFT.menu((-800, 0)), (-978, -178)); // 465px menu around a 108px dot
        assert_eq!(MAIN.menu((600, 200)), (481, 81));
        assert_eq!(LEFT.panel(Some((-800, 0)), (645, 600)), (-1428, 17));
    }

    #[test]
    fn menu_respects_taskbars_and_edges() {
        assert_eq!(MAIN.menu((0, 40)), (0, 40));
        assert_eq!(MAIN.menu((1528, 828)), (1290, 590));
        assert_eq!(LEFT.menu((-108, 612)), (-465, 255));
        assert_eq!(LEFT.menu((-1920, -300)), (-1920, -300));
    }

    #[test]
    fn restore_uses_a_real_display_even_in_a_gap() {
        for (saved, expected) in [
            ((-900, 840), (-900, 612)),
            ((-20, 810), (0, 810)),
            ((900, 200), (900, 200)),
            ((i32::MAX, i32::MAX), (1528, 828)),
            ((-32000, -32000), (-1920, -300)),
        ] {
            let area = nearest([LEFT, MAIN].iter().copied(), saved).unwrap();
            assert_eq!(area.dot(Some(saved)), expected);
        }
    }

    #[test]
    fn panel_flips_away_from_the_left_edge_and_clamps_at_the_bottom() {
        assert_eq!(LEFT.panel(Some((-1920, 612)), (645, 930)), (-1829, -210));
        assert_eq!(MAIN.panel(None, (430, 620)), (1146, 216));
    }

    #[test]
    fn oversized_windows_keep_their_top_left_visible() {
        let tiny = WorkArea { size: (60, 60), ..MAIN };
        assert_eq!(tiny.dot(None), tiny.origin);
        assert_eq!(tiny.menu((0, 40)), tiny.origin);
        assert_eq!(tiny.panel(None, (430, 620)), tiny.origin);
    }
}
