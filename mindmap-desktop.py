#!/usr/bin/env python3
"""
MindMap Desktop — Native Ubuntu desktop mind map application.

A blackboard-style mental map that can run as a desktop wallpaper (background)
or as a normal foreground window for editing.

Usage:
    mindmap-desktop              # Launch the app
    mindmap-desktop --background # Launch in wallpaper/background mode
    mindmap-desktop --toggle     # Toggle running instance between bg/fg
    mindmap-desktop --foreground # Bring running instance to foreground

Shortcuts:
    Ctrl+Shift+M    Toggle background/foreground mode
    Ctrl+S          Save mind map
    Ctrl+N          Add new node
    Delete          Delete selected node/connection
    Escape          Cancel current operation
    Ctrl+Q          Quit
    Ctrl+H          Show/hide help
    Ctrl+Plus       Zoom in
    Ctrl+Minus      Zoom out
    Ctrl+0          Reset zoom
"""

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')

from gi.repository import Gtk, Gdk, GLib, Gio, Pango
import cairo
import json
import os
import sys
import math
import signal
import subprocess
import time

# ============================================================
# Data directory
# ============================================================
DATA_DIR = os.path.join(os.path.expanduser('~'), '.config', 'mindmap-desktop')
DATA_FILE = os.path.join(DATA_DIR, 'mindmap.json')
STATE_FILE = os.path.join(DATA_DIR, 'state.json')
LOCK_FILE = os.path.join(DATA_DIR, 'mindmap.lock')
COMMAND_FILE = os.path.join(DATA_DIR, 'command')


def ensure_data_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


# ============================================================
# MindMap Data Model
# ============================================================
class Node:
    def __init__(self, node_id, x, y, title='New Node', description='',
                 width=160, height=60, color=(1, 1, 1)):
        self.id = node_id
        self.x = x
        self.y = y
        self.title = title
        self.description = description
        self.width = width
        self.height = height
        self.color = color  # (r, g, b) floats 0-1

    def contains_point(self, px, py):
        hw = self.width / 2
        hh = self.height / 2
        return (self.x - hw <= px <= self.x + hw and
                self.y - hh <= py <= self.y + hh)

    def to_dict(self):
        return {
            'id': self.id,
            'x': self.x, 'y': self.y,
            'title': self.title,
            'description': self.description,
            'width': self.width, 'height': self.height,
            'color': list(self.color)
        }

    @staticmethod
    def from_dict(d):
        return Node(
            d['id'], d['x'], d['y'],
            d.get('title', 'Node'),
            d.get('description', ''),
            d.get('width', 160), d.get('height', 60),
            tuple(d.get('color', [1, 1, 1]))
        )


class Connection:
    def __init__(self, conn_id, from_id, to_id, label='',
                 color=(0.7, 0.7, 0.7), style='solid', arrow='end'):
        self.id = conn_id
        self.from_id = from_id
        self.to_id = to_id
        self.label = label
        self.color = color
        self.style = style  # solid, dashed, dotted
        self.arrow = arrow  # none, end, start, both

    def to_dict(self):
        return {
            'id': self.id,
            'from_id': self.from_id,
            'to_id': self.to_id,
            'label': self.label,
            'color': list(self.color),
            'style': self.style,
            'arrow': self.arrow
        }

    @staticmethod
    def from_dict(d):
        return Connection(
            d['id'], d['from_id'], d['to_id'],
            d.get('label', ''),
            tuple(d.get('color', [0.7, 0.7, 0.7])),
            d.get('style', 'solid'),
            d.get('arrow', 'end')
        )


class MindMapData:
    def __init__(self):
        self.nodes = []
        self.connections = []
        self.next_node_id = 1
        self.next_conn_id = 1

    def add_node(self, x, y, title='New Node', description='', color=(1, 1, 1)):
        node = Node(self.next_node_id, x, y, title, description, color=color)
        self.next_node_id += 1
        self.nodes.append(node)
        return node

    def delete_node(self, node_id):
        self.nodes = [n for n in self.nodes if n.id != node_id]
        self.connections = [c for c in self.connections
                           if c.from_id != node_id and c.to_id != node_id]

    def add_connection(self, from_id, to_id, label='', color=(0.7, 0.7, 0.7)):
        # Prevent duplicates
        for c in self.connections:
            if ((c.from_id == from_id and c.to_id == to_id) or
                    (c.from_id == to_id and c.to_id == from_id)):
                return None
        conn = Connection(self.next_conn_id, from_id, to_id, label, color)
        self.next_conn_id += 1
        self.connections.append(conn)
        return conn

    def delete_connection(self, conn_id):
        self.connections = [c for c in self.connections if c.id != conn_id]

    def get_node(self, node_id):
        for n in self.nodes:
            if n.id == node_id:
                return n
        return None

    def node_at(self, x, y):
        for node in reversed(self.nodes):
            if node.contains_point(x, y):
                return node
        return None

    def connection_at(self, x, y, threshold=10):
        for conn in reversed(self.connections):
            fn = self.get_node(conn.from_id)
            tn = self.get_node(conn.to_id)
            if not fn or not tn:
                continue
            dist = point_to_line_dist(x, y, fn.x, fn.y, tn.x, tn.y)
            if dist < threshold:
                return conn
        return None

    def save(self, filepath=None):
        filepath = filepath or DATA_FILE
        ensure_data_dir()
        data = {
            'nodes': [n.to_dict() for n in self.nodes],
            'connections': [c.to_dict() for c in self.connections],
            'next_node_id': self.next_node_id,
            'next_conn_id': self.next_conn_id
        }
        with open(filepath, 'w') as f:
            json.dump(data, f, indent=2)

    def load(self, filepath=None):
        filepath = filepath or DATA_FILE
        if not os.path.exists(filepath):
            return False
        try:
            with open(filepath) as f:
                data = json.load(f)
            self.nodes = [Node.from_dict(d) for d in data.get('nodes', [])]
            self.connections = [Connection.from_dict(d) for d in data.get('connections', [])]
            self.next_node_id = data.get('next_node_id', 1)
            self.next_conn_id = data.get('next_conn_id', 1)
            return True
        except (json.JSONDecodeError, KeyError):
            return False

    def create_default(self, cx=600, cy=400):
        """Create a default mind map template."""
        hub = self.add_node(cx, cy, 'Work Hub', 'Central workspace', color=(0.2, 0.6, 1.0))
        hub.width = 180
        hub.height = 70

        branches = [
            ('Projects', 'Active projects & tasks', (-250, -150), (1.0, 0.3, 0.3)),
            ('Ideas', 'Brainstorming & new ideas', (0, -220), (0.3, 0.9, 0.3)),
            ('Resources', 'Links, tools, docs', (250, -150), (1.0, 0.8, 0.2)),
            ('Goals', 'Short & long term goals', (250, 150), (0.6, 0.3, 0.8)),
            ('Schedule', 'Timeline & deadlines', (0, 220), (1.0, 0.5, 0.2)),
            ('Notes', 'Quick notes & reminders', (-250, 150), (0.2, 0.8, 0.8)),
        ]

        for title, desc, (dx, dy), color in branches:
            node = self.add_node(cx + dx, cy + dy, title, desc, color=color)
            self.add_connection(hub.id, node.id, color=color)


def point_to_line_dist(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    len_sq = dx * dx + dy * dy
    if len_sq == 0:
        return math.sqrt((px - x1) ** 2 + (py - y1) ** 2)
    t = max(0, min(1, ((px - x1) * dx + (py - y1) * dy) / len_sq))
    nx = x1 + t * dx
    ny = y1 + t * dy
    return math.sqrt((px - nx) ** 2 + (py - ny) ** 2)


# ============================================================
# Canvas Drawing Widget
# ============================================================
class MindMapCanvas(Gtk.DrawingArea):
    def __init__(self, app_window):
        super().__init__()
        self.app = app_window
        self.data = app_window.data

        # View state
        self.zoom = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0

        # Interaction state
        self.selected_node = None
        self.selected_conn = None
        self.hovered_node = None
        self.dragging_node = None
        self.drag_offset_x = 0
        self.drag_offset_y = 0
        self.is_panning = False
        self.pan_start_x = 0
        self.pan_start_y = 0
        self.pan_origin_x = 0
        self.pan_origin_y = 0

        # Connect mode
        self.connect_mode = False
        self.connect_source = None

        # Animation
        self.anim_time = 0

        # Setup events
        self.set_can_focus(True)
        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK |
            Gdk.EventMask.BUTTON_RELEASE_MASK |
            Gdk.EventMask.POINTER_MOTION_MASK |
            Gdk.EventMask.SCROLL_MASK |
            Gdk.EventMask.KEY_PRESS_MASK
        )

        self.connect('draw', self.on_draw)
        self.connect('button-press-event', self.on_button_press)
        self.connect('button-release-event', self.on_button_release)
        self.connect('motion-notify-event', self.on_motion)
        self.connect('scroll-event', self.on_scroll)

        # Animation timer
        GLib.timeout_add(33, self.on_tick)

    def on_tick(self):
        self.anim_time += 0.033
        self.queue_draw()
        return True

    # ---- Coordinate transforms ----
    def screen_to_world(self, sx, sy):
        wx = (sx - self.pan_x) / self.zoom
        wy = (sy - self.pan_y) / self.zoom
        return wx, wy

    def world_to_screen(self, wx, wy):
        sx = wx * self.zoom + self.pan_x
        sy = wy * self.zoom + self.pan_y
        return sx, sy

    # ---- Drawing ----
    def on_draw(self, widget, cr):
        alloc = self.get_allocation()
        w, h = alloc.width, alloc.height

        # Black background
        cr.set_source_rgb(0.05, 0.05, 0.08)
        cr.rectangle(0, 0, w, h)
        cr.fill()

        # Subtle grid dots
        self.draw_grid(cr, w, h)

        # Apply view transform
        cr.save()
        cr.translate(self.pan_x, self.pan_y)
        cr.scale(self.zoom, self.zoom)

        # Draw connections
        for conn in self.data.connections:
            self.draw_connection(cr, conn)

        # Draw connecting line if in connect mode
        if self.connect_source and hasattr(self, '_last_mouse_x'):
            self.draw_connecting_line(cr)

        # Draw nodes
        for node in self.data.nodes:
            is_selected = (self.selected_node and self.selected_node.id == node.id)
            is_hovered = (self.hovered_node and self.hovered_node.id == node.id)
            is_connect_src = (self.connect_source and self.connect_source.id == node.id)
            self.draw_node(cr, node, is_selected, is_hovered, is_connect_src)

        cr.restore()

        # Draw mode indicator
        self.draw_mode_indicator(cr, w, h)

        return False

    def draw_grid(self, cr, w, h):
        cr.set_source_rgba(1, 1, 1, 0.03)
        gs = 40 * self.zoom
        if gs < 5:
            return
        ox = self.pan_x % gs
        oy = self.pan_y % gs
        x = ox
        while x < w:
            y = oy
            while y < h:
                cr.arc(x, y, 1, 0, 2 * math.pi)
                cr.fill()
                y += gs
            x += gs

    def draw_connection(self, cr, conn):
        fn = self.data.get_node(conn.from_id)
        tn = self.data.get_node(conn.to_id)
        if not fn or not tn:
            return

        is_selected = (self.selected_conn and self.selected_conn.id == conn.id)

        r, g, b = conn.color
        cr.set_source_rgba(r, g, b, 1.0 if is_selected else 0.6)
        cr.set_line_width(2.5 if is_selected else 1.5)

        # Line style
        if conn.style == 'dashed':
            cr.set_dash([10, 5])
        elif conn.style == 'dotted':
            cr.set_dash([3, 3])
        else:
            cr.set_dash([])

        # Edge points
        fx, fy = self.get_edge_point(fn, tn.x, tn.y)
        tx, ty = self.get_edge_point(tn, fn.x, fn.y)

        cr.move_to(fx, fy)
        cr.line_to(tx, ty)
        cr.stroke()
        cr.set_dash([])

        # Arrows
        arrow_size = 12
        if conn.arrow in ('end', 'both'):
            self.draw_arrow(cr, fx, fy, tx, ty, arrow_size, conn.color)
        if conn.arrow in ('start', 'both'):
            self.draw_arrow(cr, tx, ty, fx, fy, arrow_size, conn.color)

        # Label
        if conn.label:
            mx = (fn.x + tn.x) / 2
            my = (fn.y + tn.y) / 2
            cr.set_source_rgba(r, g, b, 0.9)
            cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
            cr.set_font_size(11)
            extents = cr.text_extents(conn.label)
            cr.move_to(mx - extents.width / 2, my - 6)
            cr.show_text(conn.label)

        # Selection highlight
        if is_selected:
            cr.set_source_rgba(1, 1, 1, 0.15)
            cr.set_line_width(6)
            cr.move_to(fx, fy)
            cr.line_to(tx, ty)
            cr.stroke()

    def get_edge_point(self, node, target_x, target_y):
        dx = target_x - node.x
        dy = target_y - node.y
        if dx == 0 and dy == 0:
            return node.x, node.y
        angle = math.atan2(dy, dx)
        hw = node.width / 2
        hh = node.height / 2
        tan_a = abs(math.tan(angle)) if abs(math.cos(angle)) > 0.001 else 999
        if tan_a <= hh / hw:
            ex = hw * (1 if math.cos(angle) >= 0 else -1)
            ey = hw * tan_a * (1 if math.sin(angle) >= 0 else -1)
        else:
            ey = hh * (1 if math.sin(angle) >= 0 else -1)
            ex = (hh / tan_a) * (1 if math.cos(angle) >= 0 else -1) if tan_a > 0.001 else 0
        return node.x + ex, node.y + ey

    def draw_arrow(self, cr, from_x, from_y, to_x, to_y, size, color):
        angle = math.atan2(to_y - from_y, to_x - from_x)
        r, g, b = color
        cr.set_source_rgba(r, g, b, 0.8)
        cr.move_to(to_x, to_y)
        cr.line_to(to_x - size * math.cos(angle - 0.35),
                   to_y - size * math.sin(angle - 0.35))
        cr.line_to(to_x - size * math.cos(angle + 0.35),
                   to_y - size * math.sin(angle + 0.35))
        cr.close_path()
        cr.fill()

    def draw_connecting_line(self, cr):
        wx, wy = self.screen_to_world(self._last_mouse_x, self._last_mouse_y)
        cr.set_source_rgba(0.3, 0.7, 1.0, 0.5)
        cr.set_line_width(2)
        cr.set_dash([6, 4])
        cr.move_to(self.connect_source.x, self.connect_source.y)
        cr.line_to(wx, wy)
        cr.stroke()
        cr.set_dash([])

    def draw_node(self, cr, node, is_selected, is_hovered, is_connect_src):
        x, y = node.x, node.y
        hw = node.width / 2
        hh = node.height / 2
        r, g, b = node.color

        # Glow/shadow
        if is_selected or is_connect_src:
            cr.set_source_rgba(r, g, b, 0.15)
            self.rounded_rect(cr, x - hw - 6, y - hh - 6, node.width + 12, node.height + 12, 12)
            cr.fill()

        # Node background (dark with slight tint)
        cr.set_source_rgba(r * 0.15, g * 0.15, b * 0.15, 0.9)
        self.rounded_rect(cr, x - hw, y - hh, node.width, node.height, 8)
        cr.fill()

        # Node border
        if is_selected or is_connect_src:
            cr.set_source_rgba(r, g, b, 1.0)
            cr.set_line_width(2.5)
        elif is_hovered:
            cr.set_source_rgba(r, g, b, 0.8)
            cr.set_line_width(2.0)
        else:
            cr.set_source_rgba(r, g, b, 0.5)
            cr.set_line_width(1.5)
        self.rounded_rect(cr, x - hw, y - hh, node.width, node.height, 8)
        cr.stroke()

        # Animated selection dash
        if is_selected or is_connect_src:
            cr.set_source_rgba(r, g, b, 0.3 + 0.15 * math.sin(self.anim_time * 3))
            cr.set_line_width(1)
            cr.set_dash([5, 5], self.anim_time * 20)
            self.rounded_rect(cr, x - hw - 4, y - hh - 4, node.width + 8, node.height + 8, 10)
            cr.stroke()
            cr.set_dash([])

        # Title text (white chalk-like)
        cr.set_source_rgba(1, 1, 1, 0.95)
        cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(13)
        title = node.title or 'Untitled'

        # Truncate if too long
        max_text_w = node.width - 16
        extents = cr.text_extents(title)
        if extents.width > max_text_w:
            while len(title) > 3 and cr.text_extents(title + '...').width > max_text_w:
                title = title[:-1]
            title = title + '...'
            extents = cr.text_extents(title)

        text_y = y - 3 if node.description else y + extents.height / 2
        cr.move_to(x - extents.width / 2, text_y)
        cr.show_text(title)

        # Description preview
        if node.description:
            cr.set_source_rgba(1, 1, 1, 0.5)
            cr.set_font_size(10)
            desc = node.description
            if len(desc) > 25:
                desc = desc[:25] + '...'
            ext2 = cr.text_extents(desc)
            cr.move_to(x - ext2.width / 2, y + 14)
            cr.show_text(desc)

        # Color dot indicator (top-left)
        cr.set_source_rgba(r, g, b, 0.8)
        cr.arc(x - hw + 10, y - hh + 10, 4, 0, 2 * math.pi)
        cr.fill()

    def rounded_rect(self, cr, x, y, w, h, r):
        cr.new_sub_path()
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()

    def draw_mode_indicator(self, cr, w, h):
        mode = 'BACKGROUND' if self.app.is_background else 'FOREGROUND'
        color = (0.3, 0.7, 1.0) if not self.app.is_background else (0.4, 0.4, 0.4)

        cr.set_source_rgba(*color, 0.7)
        cr.select_font_face('Sans', cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(11)
        text = f'[{mode}]  Ctrl+Shift+M to toggle'
        ext = cr.text_extents(text)
        cr.move_to(w - ext.width - 12, h - 8)
        cr.show_text(text)

    # ---- Mouse Events ----
    def on_button_press(self, widget, event):
        if self.app.is_background:
            return False

        wx, wy = self.screen_to_world(event.x, event.y)

        # Handle double-click
        if event.type == Gdk.EventType._2BUTTON_PRESS and event.button == 1:
            self.dragging_node = None
            self.is_panning = False
            self.handle_double_click(wx, wy)
            return True

        # Ignore triple-click
        if event.type == Gdk.EventType._3BUTTON_PRESS:
            return True

        # Middle button: pan
        if event.button == 2:
            self.is_panning = True
            self.pan_start_x = event.x
            self.pan_start_y = event.y
            self.pan_origin_x = self.pan_x
            self.pan_origin_y = self.pan_y
            return True

        # Right click: context menu
        if event.button == 3:
            node = self.data.node_at(wx, wy)
            if node:
                self.selected_node = node
                self.selected_conn = None
                self.show_node_context_menu(event, node)
            else:
                conn = self.data.connection_at(wx, wy, 10 / self.zoom)
                if conn:
                    self.selected_conn = conn
                    self.selected_node = None
                    self.show_conn_context_menu(event, conn)
            return True

        # Left click
        if event.button == 1:
            node = self.data.node_at(wx, wy)

            # Connect mode
            if self.connect_mode and node:
                if not self.connect_source:
                    self.connect_source = node
                    self.selected_node = node
                elif self.connect_source.id != node.id:
                    self.data.add_connection(self.connect_source.id, node.id)
                    self.connect_source = None
                    self.connect_mode = False
                    self.app.update_status('Connection created')
                    self.auto_save()
                return True

            # Ctrl+click for quick connect
            if node and (event.state & Gdk.ModifierType.CONTROL_MASK):
                if not self.connect_source:
                    self.connect_source = node
                    self.selected_node = node
                    self.app.update_status('Ctrl+Click another node to connect')
                elif self.connect_source.id != node.id:
                    self.data.add_connection(self.connect_source.id, node.id)
                    self.connect_source = None
                    self.app.update_status('Connection created')
                    self.auto_save()
                return True

            if node:
                self.selected_node = node
                self.selected_conn = None
                self.dragging_node = node
                self.drag_offset_x = wx - node.x
                self.drag_offset_y = wy - node.y
                # Bring to front
                self.data.nodes.remove(node)
                self.data.nodes.append(node)
            else:
                conn = self.data.connection_at(wx, wy, 10 / self.zoom)
                if conn:
                    self.selected_conn = conn
                    self.selected_node = None
                else:
                    self.selected_node = None
                    self.selected_conn = None
                    self.connect_source = None
                    # Pan with left click on empty space
                    self.is_panning = True
                    self.pan_start_x = event.x
                    self.pan_start_y = event.y
                    self.pan_origin_x = self.pan_x
                    self.pan_origin_y = self.pan_y

            self.app.update_status_bar()
            return True

        return False

    def on_button_release(self, widget, event):
        if self.dragging_node:
            self.dragging_node = None
            self.auto_save()
        if self.is_panning:
            self.is_panning = False
        return True

    def on_motion(self, widget, event):
        self._last_mouse_x = event.x
        self._last_mouse_y = event.y

        if self.app.is_background:
            return False

        wx, wy = self.screen_to_world(event.x, event.y)

        if self.is_panning:
            self.pan_x = self.pan_origin_x + (event.x - self.pan_start_x)
            self.pan_y = self.pan_origin_y + (event.y - self.pan_start_y)
            return True

        if self.dragging_node:
            self.dragging_node.x = wx - self.drag_offset_x
            self.dragging_node.y = wy - self.drag_offset_y
            return True

        # Hover detection
        node = self.data.node_at(wx, wy)
        self.hovered_node = node

        # Update cursor
        if node:
            cursor = Gdk.Cursor.new_from_name(self.get_display(), 'pointer')
        elif self.connect_mode:
            cursor = Gdk.Cursor.new_from_name(self.get_display(), 'crosshair')
        else:
            cursor = None
        self.get_window().set_cursor(cursor) if self.get_window() else None

        return True

    def on_scroll(self, widget, event):
        if self.app.is_background:
            return False

        old_zoom = self.zoom
        if event.direction == Gdk.ScrollDirection.UP:
            self.zoom = min(5.0, self.zoom * 1.1)
        elif event.direction == Gdk.ScrollDirection.DOWN:
            self.zoom = max(0.1, self.zoom / 1.1)
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            _, dx, dy = event.get_scroll_deltas()
            if dy < 0:
                self.zoom = min(5.0, self.zoom * 1.05)
            elif dy > 0:
                self.zoom = max(0.1, self.zoom / 1.05)

        # Zoom toward mouse position
        self.pan_x = event.x - (event.x - self.pan_x) * (self.zoom / old_zoom)
        self.pan_y = event.y - (event.y - self.pan_y) * (self.zoom / old_zoom)
        self.app.update_status_bar()
        return True

    # ---- Double click handling ----
    def handle_double_click(self, wx, wy):
        node = self.data.node_at(wx, wy)
        if node:
            self.app.open_node_editor(node)
        else:
            conn = self.data.connection_at(wx, wy, 10 / self.zoom)
            if conn:
                self.app.open_conn_editor(conn)
            else:
                new_node = self.data.add_node(wx, wy)
                self.selected_node = new_node
                self.app.open_node_editor(new_node)
                self.auto_save()

    # ---- Context Menus ----
    def show_node_context_menu(self, event, node):
        menu = Gtk.Menu()

        edit_item = Gtk.MenuItem(label='Edit Node')
        edit_item.connect('activate', lambda w: self.app.open_node_editor(node))
        menu.append(edit_item)

        conn_item = Gtk.MenuItem(label='Connect From Here')
        conn_item.connect('activate', lambda w: self.start_connect(node))
        menu.append(conn_item)

        dup_item = Gtk.MenuItem(label='Duplicate')
        dup_item.connect('activate', lambda w: self.duplicate_node(node))
        menu.append(dup_item)

        menu.append(Gtk.SeparatorMenuItem())

        del_item = Gtk.MenuItem(label='Delete Node')
        del_item.connect('activate', lambda w: self.delete_and_update(node.id))
        menu.append(del_item)

        menu.show_all()
        menu.popup_at_pointer(event)

    def show_conn_context_menu(self, event, conn):
        menu = Gtk.Menu()

        edit_item = Gtk.MenuItem(label='Edit Connection')
        edit_item.connect('activate', lambda w: self.app.open_conn_editor(conn))
        menu.append(edit_item)

        menu.append(Gtk.SeparatorMenuItem())

        del_item = Gtk.MenuItem(label='Delete Connection')
        del_item.connect('activate', lambda w: self.delete_conn_and_update(conn.id))
        menu.append(del_item)

        menu.show_all()
        menu.popup_at_pointer(event)

    def start_connect(self, node):
        self.connect_mode = True
        self.connect_source = node
        self.selected_node = node
        self.app.update_status('Click another node to connect')

    def duplicate_node(self, node):
        new = self.data.add_node(node.x + 30, node.y + 30,
                                 node.title + ' (copy)', node.description,
                                 color=node.color)
        new.width = node.width
        new.height = node.height
        self.selected_node = new
        self.auto_save()

    def delete_and_update(self, node_id):
        self.data.delete_node(node_id)
        self.selected_node = None
        self.app.update_status_bar()
        self.auto_save()

    def delete_conn_and_update(self, conn_id):
        self.data.delete_connection(conn_id)
        self.selected_conn = None
        self.app.update_status_bar()
        self.auto_save()

    def zoom_to_fit(self):
        if not self.data.nodes:
            self.zoom = 1.0
            self.pan_x = 0
            self.pan_y = 0
            return
        min_x = min(n.x - n.width / 2 for n in self.data.nodes)
        max_x = max(n.x + n.width / 2 for n in self.data.nodes)
        min_y = min(n.y - n.height / 2 for n in self.data.nodes)
        max_y = max(n.y + n.height / 2 for n in self.data.nodes)
        alloc = self.get_allocation()
        pad = 80
        cw = alloc.width - pad * 2
        ch = alloc.height - pad * 2
        bw = max_x - min_x
        bh = max_y - min_y
        if bw == 0 or bh == 0:
            return
        self.zoom = min(cw / bw, ch / bh, 2.0)
        self.pan_x = (alloc.width - bw * self.zoom) / 2 - min_x * self.zoom
        self.pan_y = (alloc.height - bh * self.zoom) / 2 - min_y * self.zoom
        self.app.update_status_bar()

    def auto_save(self):
        if hasattr(self, '_save_timeout') and self._save_timeout:
            GLib.source_remove(self._save_timeout)
        self._save_timeout = GLib.timeout_add(2000, self._do_auto_save)

    def _do_auto_save(self):
        self.data.save()
        self._save_timeout = None
        return False


# ============================================================
# Main Application Window
# ============================================================
class MindMapWindow(Gtk.Window):
    def __init__(self, start_background=False):
        super().__init__(title='MindMap Desktop')

        self.data = MindMapData()
        self.is_background = False
        self._double_click_timer = None

        # Load data
        if not self.data.load():
            alloc = self.get_screen().get_monitor_geometry(0)
            self.data.create_default(alloc.width // 2, alloc.height // 2)
            self.data.save()

        # Window setup
        self.set_default_size(1200, 800)
        self.set_position(Gtk.WindowPosition.CENTER)

        # Set dark theme
        settings = Gtk.Settings.get_default()
        settings.set_property('gtk-application-prefer-dark-theme', True)

        # Main layout
        self.main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(self.main_box)

        # Header bar with toolbar
        self.create_headerbar()

        # Canvas
        self.canvas = MindMapCanvas(self)
        self.main_box.pack_start(self.canvas, True, True, 0)

        # Status bar
        self.statusbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.statusbar.set_spacing(20)
        self.statusbar.get_style_context().add_class('statusbar')

        self.status_label = Gtk.Label(label='Ready')
        self.status_label.set_halign(Gtk.Align.START)
        self.statusbar.pack_start(self.status_label, True, True, 8)

        self.zoom_label = Gtk.Label(label='Zoom: 100%')
        self.statusbar.pack_end(self.zoom_label, False, False, 8)

        self.node_count_label = Gtk.Label(label='Nodes: 0 | Connections: 0')
        self.statusbar.pack_end(self.node_count_label, False, False, 8)

        self.main_box.pack_end(self.statusbar, False, False, 0)

        # Key events
        self.connect('key-press-event', self.on_key_press)
        self.connect('delete-event', self.on_delete_event)

        # Double-click is handled inside canvas on_button_press directly

        # Apply CSS
        self.apply_css()

        # Update status
        self.update_status_bar()

        # Show window
        self.show_all()

        # Start in background if requested
        if start_background:
            GLib.idle_add(self.set_background_mode, True)

        # Watch for toggle commands
        GLib.timeout_add(500, self.check_commands)

    def create_headerbar(self):
        hb = Gtk.HeaderBar()
        hb.set_show_close_button(True)
        hb.set_title('MindMap Desktop')
        hb.set_subtitle('Blackboard Mental Map')
        self.set_titlebar(hb)

        # Left side buttons
        add_btn = Gtk.Button(label='+ Node')
        add_btn.set_tooltip_text('Add new node (Ctrl+N)')
        add_btn.connect('clicked', lambda w: self.add_node_at_center())
        hb.pack_start(add_btn)

        connect_btn = Gtk.ToggleButton(label='Connect')
        connect_btn.set_tooltip_text('Connect mode (click two nodes)')
        connect_btn.connect('toggled', self.on_connect_toggle)
        self.connect_btn = connect_btn
        hb.pack_start(connect_btn)

        sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
        hb.pack_start(sep)

        # Zoom buttons
        zoom_in_btn = Gtk.Button(label='+')
        zoom_in_btn.set_tooltip_text('Zoom in')
        zoom_in_btn.connect('clicked', lambda w: self.zoom_by(0.2))
        hb.pack_start(zoom_in_btn)

        zoom_out_btn = Gtk.Button(label='-')
        zoom_out_btn.set_tooltip_text('Zoom out')
        zoom_out_btn.connect('clicked', lambda w: self.zoom_by(-0.2))
        hb.pack_start(zoom_out_btn)

        fit_btn = Gtk.Button(label='Fit')
        fit_btn.set_tooltip_text('Fit all nodes')
        fit_btn.connect('clicked', lambda w: self.canvas.zoom_to_fit())
        hb.pack_start(fit_btn)

        # Right side buttons
        mode_btn = Gtk.Button(label='Wallpaper')
        mode_btn.set_tooltip_text('Toggle wallpaper mode (Ctrl+Shift+M)')
        mode_btn.connect('clicked', lambda w: self.toggle_mode())
        hb.pack_end(mode_btn)

        save_btn = Gtk.Button(label='Save')
        save_btn.set_tooltip_text('Save (Ctrl+S)')
        save_btn.connect('clicked', lambda w: self.save_map())
        hb.pack_end(save_btn)

        help_btn = Gtk.Button(label='?')
        help_btn.set_tooltip_text('Help (Ctrl+H)')
        help_btn.connect('clicked', lambda w: self.show_help())
        hb.pack_end(help_btn)

    def apply_css(self):
        css = b"""
        .statusbar {
            background-color: #111118;
            border-top: 1px solid #222233;
            padding: 2px 0;
            min-height: 24px;
        }
        .statusbar label {
            color: #667788;
            font-size: 11px;
        }
        window {
            background-color: #0d0d12;
        }
        headerbar {
            background: linear-gradient(to bottom, #16213e, #0f1a2e);
            border-bottom: 1px solid #0a0f1a;
        }
        button {
            background: alpha(white, 0.08);
            border: 1px solid alpha(white, 0.12);
            color: #ccccdd;
            border-radius: 4px;
            padding: 4px 10px;
        }
        button:hover {
            background: alpha(white, 0.15);
        }
        button:active, togglebutton:checked {
            background: #3498db;
            color: white;
        }
        """
        provider = Gtk.CssProvider()
        provider.load_from_data(css)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    # ---- Double Click Detection ----

    # ---- Keyboard Shortcuts ----
    def on_key_press(self, widget, event):
        ctrl = event.state & Gdk.ModifierType.CONTROL_MASK
        shift = event.state & Gdk.ModifierType.SHIFT_MASK
        key = Gdk.keyval_name(event.keyval)

        # Ctrl+Shift+M: Toggle mode
        if ctrl and shift and key in ('m', 'M'):
            self.toggle_mode()
            return True

        # Background mode blocks all other shortcuts
        if self.is_background:
            return False

        # Ctrl+S: Save
        if ctrl and key == 's':
            self.save_map()
            return True

        # Ctrl+N: New node
        if ctrl and key == 'n':
            self.add_node_at_center()
            return True

        # Ctrl+H: Help
        if ctrl and key == 'h':
            self.show_help()
            return True

        # Ctrl+Q: Quit
        if ctrl and key == 'q':
            self.quit_app()
            return True

        # Ctrl+Plus: Zoom in
        if ctrl and key in ('plus', 'equal', 'KP_Add'):
            self.zoom_by(0.2)
            return True

        # Ctrl+Minus: Zoom out
        if ctrl and key in ('minus', 'KP_Subtract'):
            self.zoom_by(-0.2)
            return True

        # Ctrl+0: Reset zoom
        if ctrl and key == '0':
            self.canvas.zoom = 1.0
            self.canvas.pan_x = 0
            self.canvas.pan_y = 0
            self.update_status_bar()
            return True

        # Delete: Delete selected
        if key in ('Delete', 'BackSpace'):
            if self.canvas.selected_node:
                self.canvas.delete_and_update(self.canvas.selected_node.id)
            elif self.canvas.selected_conn:
                self.canvas.delete_conn_and_update(self.canvas.selected_conn.id)
            return True

        # Escape: Cancel
        if key == 'Escape':
            self.canvas.connect_mode = False
            self.canvas.connect_source = None
            self.canvas.selected_node = None
            self.canvas.selected_conn = None
            self.connect_btn.set_active(False)
            self.update_status('Ready')
            return True

        return False

    # ---- Mode Toggle ----
    def toggle_mode(self):
        self.set_background_mode(not self.is_background)

    def set_background_mode(self, background):
        self.is_background = background

        if background:
            # BACKGROUND MODE: fullscreen, below all windows, click-through
            self.set_decorated(False)
            self.set_skip_taskbar_hint(True)
            self.set_skip_pager_hint(True)
            self.set_keep_below(True)
            self.set_type_hint(Gdk.WindowTypeHint.DESKTOP)

            # Fullscreen on primary monitor
            screen = self.get_screen()
            monitor = screen.get_primary_monitor()
            geom = screen.get_monitor_geometry(monitor)
            self.move(geom.x, geom.y)
            self.resize(geom.width, geom.height)

            # Make click-through by setting input shape to empty
            if self.get_window():
                empty_region = cairo.Region(cairo.RectangleInt(0, 0, 0, 0))
                self.get_window().input_shape_combine_region(empty_region, 0, 0)

            # Hide toolbar/status in background
            self.statusbar.hide()

            self.update_status('Background mode — Ctrl+Shift+M to bring to foreground')
        else:
            # FOREGROUND MODE: normal decorated window
            self.set_type_hint(Gdk.WindowTypeHint.NORMAL)
            self.set_decorated(True)
            self.set_skip_taskbar_hint(False)
            self.set_skip_pager_hint(False)
            self.set_keep_below(False)

            # Reset input shape (accept all clicks)
            if self.get_window():
                self.get_window().input_shape_combine_region(None, 0, 0)

            # Restore to a normal window
            self.unfullscreen()
            screen = self.get_screen()
            monitor = screen.get_primary_monitor()
            geom = screen.get_monitor_geometry(monitor)
            self.resize(int(geom.width * 0.75), int(geom.height * 0.75))
            self.set_position(Gtk.WindowPosition.CENTER)

            # Show toolbar/status
            self.statusbar.show()

            # Bring to front
            self.present()
            self.grab_focus()

            self.update_status('Foreground mode — Edit your mind map')

        self.update_status_bar()

    # ---- Check for external toggle commands ----
    def check_commands(self):
        try:
            if os.path.exists(COMMAND_FILE):
                with open(COMMAND_FILE) as f:
                    cmd = f.read().strip()
                os.remove(COMMAND_FILE)

                if cmd == 'toggle':
                    self.toggle_mode()
                elif cmd == 'foreground':
                    self.set_background_mode(False)
                elif cmd == 'background':
                    self.set_background_mode(True)
        except (IOError, OSError):
            pass
        return True

    # ---- Actions ----
    def add_node_at_center(self):
        alloc = self.canvas.get_allocation()
        cx = alloc.width / 2
        cy = alloc.height / 2
        wx, wy = self.canvas.screen_to_world(cx, cy)
        node = self.data.add_node(wx, wy)
        self.canvas.selected_node = node
        self.open_node_editor(node)
        self.update_status_bar()

    def zoom_by(self, delta):
        alloc = self.canvas.get_allocation()
        cx, cy = alloc.width / 2, alloc.height / 2
        old = self.canvas.zoom
        self.canvas.zoom = max(0.1, min(5.0, self.canvas.zoom + delta))
        self.canvas.pan_x = cx - (cx - self.canvas.pan_x) * (self.canvas.zoom / old)
        self.canvas.pan_y = cy - (cy - self.canvas.pan_y) * (self.canvas.zoom / old)
        self.update_status_bar()

    def on_connect_toggle(self, btn):
        self.canvas.connect_mode = btn.get_active()
        if not btn.get_active():
            self.canvas.connect_source = None
            self.update_status('Ready')
        else:
            self.update_status('Click a node to start connecting')

    def save_map(self):
        self.data.save()
        self.update_status('Mind map saved!')

    def quit_app(self):
        self.data.save()
        try:
            os.remove(LOCK_FILE)
        except OSError:
            pass
        Gtk.main_quit()

    def on_delete_event(self, widget, event):
        self.quit_app()
        return True

    # ---- Node Editor Dialog ----
    def open_node_editor(self, node):
        dialog = Gtk.Dialog(
            title='Edit Node', parent=self,
            flags=Gtk.DialogFlags.MODAL | Gtk.DialogFlags.DESTROY_WITH_PARENT
        )
        dialog.add_buttons(
            'Cancel', Gtk.ResponseType.CANCEL,
            'Delete', Gtk.ResponseType.REJECT,
            'Save', Gtk.ResponseType.OK
        )
        dialog.set_default_size(380, -1)

        content = dialog.get_content_area()
        content.set_spacing(8)
        content.set_margin_start(16)
        content.set_margin_end(16)
        content.set_margin_top(12)
        content.set_margin_bottom(8)

        # Title
        title_label = Gtk.Label(label='Title:')
        title_label.set_halign(Gtk.Align.START)
        content.add(title_label)
        title_entry = Gtk.Entry()
        title_entry.set_text(node.title)
        content.add(title_entry)

        # Description
        desc_label = Gtk.Label(label='Description:')
        desc_label.set_halign(Gtk.Align.START)
        content.add(desc_label)
        desc_view = Gtk.TextView()
        desc_view.set_wrap_mode(Gtk.WrapMode.WORD)
        desc_buf = desc_view.get_buffer()
        desc_buf.set_text(node.description or '')
        desc_scroll = Gtk.ScrolledWindow()
        desc_scroll.set_min_content_height(80)
        desc_scroll.add(desc_view)
        content.add(desc_scroll)

        # Color
        color_label = Gtk.Label(label='Color:')
        color_label.set_halign(Gtk.Align.START)
        content.add(color_label)

        color_box = Gtk.Box(spacing=6)
        colors = [
            (1.0, 0.3, 0.3), (1.0, 0.5, 0.2), (1.0, 0.8, 0.2),
            (0.3, 0.9, 0.3), (0.2, 0.6, 1.0), (0.6, 0.3, 0.8),
            (0.2, 0.8, 0.8), (1.0, 1.0, 1.0), (1.0, 0.2, 0.5),
            (0.0, 0.75, 0.85)
        ]
        color_buttons = []
        selected_color = [node.color]

        for c in colors:
            btn = Gtk.Button()
            btn.set_size_request(28, 28)

            # Set button color via CSS
            css_color = f'rgb({int(c[0]*255)},{int(c[1]*255)},{int(c[2]*255)})'
            provider = Gtk.CssProvider()
            css = f'button {{ background: {css_color}; min-width: 24px; min-height: 24px; border-radius: 14px; }}'
            provider.load_from_data(css.encode())
            btn.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_USER)

            def on_color_click(w, col=c):
                selected_color[0] = col

            btn.connect('clicked', on_color_click)
            color_box.add(btn)
            color_buttons.append(btn)

        content.add(color_box)

        # Size
        size_label = Gtk.Label(label='Width:')
        size_label.set_halign(Gtk.Align.START)
        content.add(size_label)
        size_adj = Gtk.Adjustment(value=node.width, lower=80, upper=300, step_increment=10)
        size_scale = Gtk.Scale(adjustment=size_adj, orientation=Gtk.Orientation.HORIZONTAL)
        size_scale.set_digits(0)
        content.add(size_scale)

        content.show_all()

        response = dialog.run()

        if response == Gtk.ResponseType.OK:
            node.title = title_entry.get_text() or 'Untitled'
            start, end = desc_buf.get_bounds()
            node.description = desc_buf.get_text(start, end, False)
            node.color = selected_color[0]
            node.width = int(size_scale.get_value())
            node.height = max(50, int(node.width * 0.4))
            self.canvas.auto_save()
        elif response == Gtk.ResponseType.REJECT:
            self.data.delete_node(node.id)
            self.canvas.selected_node = None
            self.canvas.auto_save()
            self.update_status_bar()

        dialog.destroy()

    # ---- Connection Editor Dialog ----
    def open_conn_editor(self, conn):
        dialog = Gtk.Dialog(
            title='Edit Connection', parent=self,
            flags=Gtk.DialogFlags.MODAL | Gtk.DialogFlags.DESTROY_WITH_PARENT
        )
        dialog.add_buttons(
            'Cancel', Gtk.ResponseType.CANCEL,
            'Delete', Gtk.ResponseType.REJECT,
            'Save', Gtk.ResponseType.OK
        )
        dialog.set_default_size(320, -1)

        content = dialog.get_content_area()
        content.set_spacing(8)
        content.set_margin_start(16)
        content.set_margin_end(16)
        content.set_margin_top(12)
        content.set_margin_bottom(8)

        # Label
        label_lbl = Gtk.Label(label='Label:')
        label_lbl.set_halign(Gtk.Align.START)
        content.add(label_lbl)
        label_entry = Gtk.Entry()
        label_entry.set_text(conn.label or '')
        content.add(label_entry)

        # Style
        style_lbl = Gtk.Label(label='Line Style:')
        style_lbl.set_halign(Gtk.Align.START)
        content.add(style_lbl)
        style_combo = Gtk.ComboBoxText()
        for s in ['solid', 'dashed', 'dotted']:
            style_combo.append_text(s)
        style_combo.set_active(['solid', 'dashed', 'dotted'].index(conn.style))
        content.add(style_combo)

        # Arrow
        arrow_lbl = Gtk.Label(label='Arrow:')
        arrow_lbl.set_halign(Gtk.Align.START)
        content.add(arrow_lbl)
        arrow_combo = Gtk.ComboBoxText()
        for a in ['none', 'end', 'start', 'both']:
            arrow_combo.append_text(a)
        arrow_combo.set_active(['none', 'end', 'start', 'both'].index(conn.arrow))
        content.add(arrow_combo)

        # Color
        color_label = Gtk.Label(label='Color:')
        color_label.set_halign(Gtk.Align.START)
        content.add(color_label)

        color_box = Gtk.Box(spacing=6)
        conn_colors = [
            (1.0, 1.0, 1.0), (1.0, 0.3, 0.3), (0.3, 0.9, 0.3),
            (0.2, 0.6, 1.0), (1.0, 0.8, 0.2), (0.6, 0.3, 0.8)
        ]
        selected_color = [conn.color]

        for c in conn_colors:
            btn = Gtk.Button()
            btn.set_size_request(28, 28)
            css_color = f'rgb({int(c[0]*255)},{int(c[1]*255)},{int(c[2]*255)})'
            provider = Gtk.CssProvider()
            css = f'button {{ background: {css_color}; min-width: 24px; min-height: 24px; border-radius: 14px; }}'
            provider.load_from_data(css.encode())
            btn.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_USER)

            def on_color_click(w, col=c):
                selected_color[0] = col
            btn.connect('clicked', on_color_click)
            color_box.add(btn)

        content.add(color_box)
        content.show_all()

        response = dialog.run()

        if response == Gtk.ResponseType.OK:
            conn.label = label_entry.get_text()
            conn.style = style_combo.get_active_text()
            conn.arrow = arrow_combo.get_active_text()
            conn.color = selected_color[0]
            self.canvas.auto_save()
        elif response == Gtk.ResponseType.REJECT:
            self.data.delete_connection(conn.id)
            self.canvas.selected_conn = None
            self.canvas.auto_save()
            self.update_status_bar()

        dialog.destroy()

    # ---- Help Dialog ----
    def show_help(self):
        dialog = Gtk.Dialog(
            title='MindMap Desktop — Help', parent=self,
            flags=Gtk.DialogFlags.MODAL | Gtk.DialogFlags.DESTROY_WITH_PARENT
        )
        dialog.add_buttons('Got it!', Gtk.ResponseType.OK)
        dialog.set_default_size(500, -1)

        content = dialog.get_content_area()
        content.set_margin_start(20)
        content.set_margin_end(20)
        content.set_margin_top(16)
        content.set_margin_bottom(8)

        help_text = """<b>MindMap Desktop — Blackboard Mental Map</b>

<b>Mouse Controls:</b>
  <b>Double-click canvas</b> — Add new node
  <b>Click + Drag node</b> — Move node
  <b>Double-click node</b> — Edit node
  <b>Right-click node</b> — Context menu
  <b>Ctrl + Click two nodes</b> — Connect them
  <b>Double-click connection</b> — Edit connection
  <b>Scroll wheel</b> — Zoom in/out
  <b>Drag empty space</b> — Pan canvas

<b>Keyboard Shortcuts:</b>
  <b>Ctrl+Shift+M</b> — Toggle wallpaper/foreground mode
  <b>Ctrl+S</b> — Save mind map
  <b>Ctrl+N</b> — Add new node
  <b>Ctrl+H</b> — Show this help
  <b>Delete</b> — Delete selected node/connection
  <b>Escape</b> — Cancel current operation
  <b>Ctrl+Q</b> — Quit

<b>CLI Commands:</b>
  <tt>mindmap-desktop</tt> — Launch app
  <tt>mindmap-desktop --background</tt> — Launch as wallpaper
  <tt>mindmap-desktop --toggle</tt> — Toggle bg/fg mode
  <tt>mindmap-desktop --foreground</tt> — Bring to front

<b>Background mode:</b> App becomes your desktop wallpaper.
  No clicking possible. Use Ctrl+Shift+M to bring it back.

<b>Foreground mode:</b> Normal window for editing your mind map."""

        label = Gtk.Label()
        label.set_markup(help_text)
        label.set_line_wrap(True)
        label.set_halign(Gtk.Align.START)
        content.add(label)
        content.show_all()

        dialog.run()
        dialog.destroy()

    # ---- Status Bar ----
    def update_status(self, msg):
        self.status_label.set_text(msg)

    def update_status_bar(self):
        self.node_count_label.set_text(
            f'Nodes: {len(self.data.nodes)} | Connections: {len(self.data.connections)}')
        self.zoom_label.set_text(f'Zoom: {int(self.canvas.zoom * 100)}%')
        mode = 'Background' if self.is_background else 'Foreground'
        self.status_label.set_text(f'{mode} mode')


# ============================================================
# CLI command handling
# ============================================================
def send_command(cmd):
    """Send a command to a running instance."""
    ensure_data_dir()
    with open(COMMAND_FILE, 'w') as f:
        f.write(cmd)


def is_running():
    """Check if an instance is already running."""
    if not os.path.exists(LOCK_FILE):
        return False
    try:
        with open(LOCK_FILE) as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)  # Check if process exists
        return True
    except (ValueError, OSError):
        return False


def create_lock():
    ensure_data_dir()
    with open(LOCK_FILE, 'w') as f:
        f.write(str(os.getpid()))


def remove_lock():
    try:
        os.remove(LOCK_FILE)
    except OSError:
        pass


# ============================================================
# Desktop file installer
# ============================================================
def install_desktop_entry():
    """Install a .desktop file so the app appears in the app launcher."""
    script_path = os.path.abspath(__file__)
    desktop_dir = os.path.expanduser('~/.local/share/applications')
    os.makedirs(desktop_dir, exist_ok=True)

    desktop_content = f"""[Desktop Entry]
Name=MindMap Desktop
Comment=Blackboard mental map for your desktop
Exec=/usr/bin/python3 {script_path}
Icon=preferences-desktop-wallpaper
Terminal=false
Type=Application
Categories=Utility;Office;
Keywords=mindmap;notes;wallpaper;brainstorm;
StartupNotify=true
"""
    desktop_file = os.path.join(desktop_dir, 'mindmap-desktop.desktop')
    with open(desktop_file, 'w') as f:
        f.write(desktop_content)
    os.chmod(desktop_file, 0o755)
    print(f'Desktop entry installed: {desktop_file}')


# ============================================================
# Main
# ============================================================
def main():
    import argparse
    parser = argparse.ArgumentParser(description='MindMap Desktop — Blackboard mental map')
    parser.add_argument('--background', action='store_true',
                        help='Start in background/wallpaper mode')
    parser.add_argument('--toggle', action='store_true',
                        help='Toggle running instance between bg/fg')
    parser.add_argument('--foreground', action='store_true',
                        help='Bring running instance to foreground')
    parser.add_argument('--install', action='store_true',
                        help='Install desktop entry for app launcher')
    args = parser.parse_args()

    if args.install:
        install_desktop_entry()
        return

    if args.toggle:
        if is_running():
            send_command('toggle')
            print('Toggle command sent.')
        else:
            print('No running instance. Starting new...')
            create_lock()
            signal.signal(signal.SIGINT, lambda s, f: (remove_lock(), Gtk.main_quit()))
            win = MindMapWindow(start_background=False)
            Gtk.main()
            remove_lock()
        return

    if args.foreground:
        if is_running():
            send_command('foreground')
            print('Foreground command sent.')
        else:
            print('No running instance found.')
        return

    if is_running():
        if args.background:
            send_command('background')
        else:
            send_command('foreground')
        print('Instance already running. Command sent.')
        return

    # Start new instance
    create_lock()
    signal.signal(signal.SIGINT, lambda s, f: (remove_lock(), Gtk.main_quit()))

    win = MindMapWindow(start_background=args.background)
    Gtk.main()
    remove_lock()


if __name__ == '__main__':
    main()
