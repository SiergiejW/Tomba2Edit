"""Native event pages and an editable, relocatable action stack."""
from copy import deepcopy
from pathlib import Path
from PyQt6.QtCore import Qt,QObject,pyqtSignal,QBuffer,QByteArray,QIODevice,QTimer,QSize
from threading import Thread
from PyQt6.QtMultimedia import QAudioOutput,QMediaPlayer
from PyQt6.QtCore import QPointF,QRectF
from PyQt6.QtGui import QColor,QFont,QIcon,QPainter,QPen,QPolygonF
from PyQt6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QComboBox,
    QListWidget,QListWidgetItem,QFormLayout,QSpinBox,QPushButton,QMessageBox,QCheckBox,QWidget,QPlainTextEdit,QSplitter,QTabWidget,
    QTabBar,QGroupBox,QLineEdit,QFrame,QGridLayout,QStyle,QStyledItemDelegate,QMenu,QInputDialog,
    QTreeWidget,QTreeWidgetItem,QStackedWidget)
from game import native_blocks
from gui.level import c_syntax,script_blocks
from game import event_script as script
from gui import theme
from gui.i18n import tr as _tr, N_

class VoiceDecode(QObject):
    decoded=pyqtSignal(object)
    def __init__(self,image,overlay,masters,master,entry,parent):
        super().__init__(parent);self.args=(image,overlay,masters,master,entry)
        self.worker=None
    def start(self):
        self.worker=Thread(target=self.run,daemon=True);self.worker.start()
    def isRunning(self):return bool(self.worker and self.worker.is_alive())
    def emit_result(self,result):
        try:self.decoded.emit(result)
        except RuntimeError:pass  # The editor may have closed while decoding.
    def run(self):
        try:
            from formats.text.voice_link import VoiceLink
            link=VoiceLink();image,overlay,masters,master,entry=self.args
            error=link.set_image(image)
            if error:raise ValueError(error)
            link.set_overlay(overlay);link.set_masters(masters)
            self.emit_result(link.clip_for(entry,master))
        except Exception as exc:self.emit_result((None,0,str(exc)))

class AnimationDecode(VoiceDecode):
    def __init__(self,scene,instance,command,parent,animations=None):
        QObject.__init__(self,parent);self.args=(scene,instance,deepcopy(command),120,animations);self.worker=None
    def run(self):
        try:
            from game.event_preview import animation_frames
            self.emit_result(animation_frames(*self.args))
        except Exception as exc:self.emit_result(([],str(exc),None))

class MusicDecode(VoiceDecode):
    def __init__(self,snd,overlay_name,overlay,cue,parent):
        QObject.__init__(self,parent);self.args=(snd,overlay_name,overlay,cue);self.worker=None
    def run(self):
        try:
            from game.event_preview import music_cue
            self.emit_result(music_cue(*self.args))
        except Exception as exc:self.emit_result((None,str(exc)))


class ResidentVoiceDecode(VoiceDecode):
    def __init__(self,exe,image,voice_id,parent):
        QObject.__init__(self,parent);self.args=(exe,image,voice_id);self.worker=None
    def run(self):
        try:
            from game.event_preview import resident_voice_samples
            self.emit_result(resident_voice_samples(*self.args))
        except Exception as exc:self.emit_result((None,0,str(exc)))


# Row colours by what an action does.
CATEGORY = {**{op:'#5aa9ff' for op in (0,1,2,3,13,14,40,46,47)}, **{op:'#e0b24f' for op in (42,43,44)},
    **{op:'#7fd18b' for op in (28,29,30,55,57)}, **{op:'#f08c4a' for op in (17,31,35,36,37,49,52,54,56,58,59)},
    **{op:'#c08cff' for op in (8,21,22,23,24,25)}, **{op:'#a0a0a0' for op in (4,5,6,7,9,10)}, 11:'#4fd1c5', 62:'#ff6b6b'}
# The same, on a light ground: RPG Maker 2003's command colours.
CATEGORY_LIGHT = {**{op:'#000080' for op in (0,1,2,3,13,14,40)}, **{op:'#008080' for op in (11,46,47)},
    **{op:'#0000ff' for op in (42,43,44)}, **{op:'#800080' for op in (28,29,30,55,57)},
    **{op:'#800000' for op in (17,31,35,36,37,49,52,54,56,58,59)},
    **{op:'#806000' for op in (8,21,22,23,24,25)}, **{op:'#c00040' for op in (4,5,6,7,9,10)}, 62:'#c00000'}
PATH_TAB_OPS = frozenset((5,17,21,22,23,24,31,35,36,37,49))
ANIMATION_OPS = frozenset((1,30,57,58))   # an animation on the entity
TOMBA_OPS = frozenset((55,57,58))         # an animation on Tomba
CAMERA_OPS = frozenset((21,22,23,24,25))
TOMBA_PLACE_OPS = frozenset((49,54,56))   # where Tomba stands / faces
MODEL_TAB_OPS = frozenset((28,29,30,55,57,58))
TEXT_TAB_OPS = frozenset((0,1,11,40,46,47))

class PathPreview(QWidget):
    """Top-down sketch of where the actions move the entity and camera."""
    COLORS = {'move':'#f08c4a','set':'#f0d04a','camera':'#c08cff','camera-tomba':'#c08cff','wait':'#a0a0a0'}
    def __init__(self,parent=None):
        super().__init__(parent);self.steps=[];self.selected=None;self.start=None;self.others=[];self.note=''
        self.setMinimumHeight(240)
    def set(self,steps,selected,start,others,note):
        self.steps,self.selected,self.start,self.others,self.note=steps,selected,start,others,note;self.update()
    def paintEvent(self,event):
        import math
        p=QPainter(self);p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(),QColor('#1d1f23'))
        if self.start is None:
            p.setPen(QColor('#bbb'));p.drawText(self.rect(),Qt.AlignmentFlag.AlignCenter,_tr('No position for this entity.'));return
        points=[self.start]+[s[2] for s in self.steps]+[s[3] for s in self.steps]
        xs=[q[0] for q in points];ds=[q[2] for q in points]
        near=[o for o in self.others if min(xs)-1500<=o[0]<=max(xs)+1500 and min(ds)-1500<=o[2]<=max(ds)+1500]
        xs+=[o[0] for o in near];ds+=[o[2] for o in near]
        span=max(max(xs)-min(xs),max(ds)-min(ds),400)*1.15
        cx,cd=(max(xs)+min(xs))/2,(max(ds)+min(ds))/2
        w,h=self.width(),self.height()-34;scale=min(w,h)/span
        def at(q):return QPointF(w/2+(q[0]-cx)*scale,34+h/2+(q[2]-cd)*scale)
        p.setPen(QPen(QColor('#2c3036'),1))
        grid=10**max(1,len(str(int(span/8)))-1)
        g=int((cx-span/2)//grid)*grid
        while g<cx+span/2:
            x=at((g,0,cd)).x();p.drawLine(QPointF(x,34),QPointF(x,self.height()));g+=grid
        g=int((cd-span/2)//grid)*grid
        while g<cd+span/2:
            y=at((cx,0,g)).y();p.drawLine(QPointF(0,y),QPointF(w,y));g+=grid
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor('#555b66'))
        for o in near:p.drawEllipse(at(o),3,3)
        total=0
        for row,kind,a,b,ticks in self.steps:
            chosen=row==self.selected
            color=QColor(self.COLORS.get(kind,'#ddd'))
            if not chosen and self.selected is not None:color.setAlpha(150)
            p.setPen(QPen(color,4 if chosen else 2,Qt.PenStyle.DashLine if kind.startswith('camera') else Qt.PenStyle.SolidLine))
            if kind in ('move','set'):
                p.drawLine(at(a),at(b))
                d=at(b)-at(a);length=math.hypot(d.x(),d.y())
                if length>8:
                    u=QPointF(d.x()/length,d.y()/length);n=QPointF(-u.y(),u.x());tip=at(b)
                    p.setBrush(color);p.drawPolygon(QPolygonF([tip,tip-u*10+n*5,tip-u*10-n*5]))
            elif kind=='camera':
                p.drawLine(at(a),at(b));p.setBrush(Qt.BrushStyle.NoBrush);q=at(b);p.drawRect(QRectF(q.x()-5,q.y()-5,10,10))
            if ticks:total+=ticks
        p.setPen(Qt.PenStyle.NoPen);p.setBrush(QColor('#6fcf78'));p.drawEllipse(at(self.start),6,6)
        p.setPen(QColor('#ddd'))
        p.drawText(QRectF(6,4,w-12,28),Qt.AlignmentFlag.AlignLeft|Qt.AlignmentFlag.AlignVCenter,
                   _tr('{0}   ● start  ▲ move  ▢ camera focus   known time so far ≈ {1:.2f} s ({2} ticks)').format(self.note, total/30, total))


ROW_ROLE = Qt.ItemDataRole.UserRole+1
GROUP_ROLE=Qt.ItemDataRole.UserRole+41    # where the row stands in an animation-and-text run
CODE_ROLE=Qt.ItemDataRole.UserRole+40     # a line of C: whether it starts inside a comment


def row_colour(opcode):
    """A command's text colour under the theme in use."""
    if theme.is_bright():return CATEGORY_LIGHT.get(opcode)
    return CATEGORY.get(opcode,'#d8d8d8')


def readable(colour,ground):
    """`colour` (QColor) moved towards white or black until it reads on `ground`: the row colours are chosen by
    theme name, and a theme whose name says light but paints dark (or the reverse) left them unreadable."""
    def lum(c):return 0.299*c.red()+0.587*c.green()+0.114*c.blue()
    c=QColor(colour)
    if abs(lum(c)-lum(ground))>=110:return c
    target=QColor('#ffffff') if lum(ground)<128 else QColor('#000000')
    for step in range(1,11):
        mixed=QColor(round(c.red()+(target.red()-c.red())*step/10),round(c.green()+(target.green()-c.green())*step/10),
                     round(c.blue()+(target.blue()-c.blue())*step/10))
        if abs(lum(mixed)-lum(ground))>=110:return mixed
    return target


class RowDelegate(QStyledItemDelegate):
    """Paints a command as RPG Maker does: "@>" then the command in its
    colour, on alternating bands. Number and jump notes stay grey."""
    def _parts(self,index):
        return index.data(ROW_ROLE)
    def paint(self,painter,option,index):
        parts=self._parts(index)
        code=index.data(CODE_ROLE)
        if code is not None:return self._paint_code(painter,option,index,code)
        if not parts:return super().paint(painter,option,index)
        number,indent,text,suffix,colour=parts
        pal=option.palette;r=option.rect
        selected=bool(option.state&QStyle.StateFlag.State_Selected)
        modern=not theme.is_grey() and theme.current_theme() in ('modern','modern_bright','modern_pink')
        if modern:
            # The modern stylesheets paint the list from the theme's own colours; the widget palette can say
            # something else entirely (the strawberry theme's is dark under a pink pane), so read the same ones.
            c=theme.colours()
            ground=QColor(c['accent_dim']) if selected else QColor(theme._mix(c['panel'],c['text'],0.06) if index.row()%2 else c['panel'])
            text_colour=QColor(c['text'])
        elif selected:ground=pal.highlight().color();text_colour=pal.highlightedText().color()
        else:
            ground=QColor('#e4ecf2') if theme.is_grey() and index.row()%2 else (
                QColor(theme._mix(pal.base().color().name(),pal.text().color().name(),0.06)) if index.row()%2 and not theme.is_grey() else pal.base().color())
            text_colour=pal.text().color()
        painter.save();painter.fillRect(r,ground);painter.setFont(option.font)
        block=index.data(script_blocks.BLOCK_ROLE)
        full=r
        if block:
            # Only the command line takes the selection colour; its rows stay readable in their own.
            r=r.adjusted(0,0,0,-len(block)*script_blocks.line_height(option.fontMetrics))
            below=ground
            if selected:
                below=QColor(theme.colours()['panel']) if modern else pal.base().color()
                painter.fillRect(full.adjusted(0,r.height(),0,0),below)
                painter.fillRect(full.adjusted(0,r.height(),3-full.width(),0),ground)
            script_blocks.paint_rows(painter,full,option.fontMetrics,block,index.data(script_blocks.ACTIVE_ROLE) or (),
                full.left()+3+option.fontMetrics.horizontalAdvance(f'{number:02d} {indent}  '),None,readable,below)
        plain=text_colour
        dim=plain if selected else QColor('#808080')
        fm=option.fontMetrics;x=r.left()+3
        group=index.data(GROUP_ROLE)
        for piece,pen in ((f'{number:02d} ',dim),(indent,dim),('    ' if group else '',dim),('@>',plain),
                          (text,plain if selected or not colour else readable(QColor(colour),ground)),
                          ('   '+suffix if suffix else '',dim)):
            if not piece:continue
            painter.setPen(pen)
            room=r.right()-x-4
            if room<=0:break
            shown=fm.elidedText(piece,Qt.TextElideMode.ElideRight,room) if fm.horizontalAdvance(piece)>room else piece
            if shown!=piece and not shown.endswith('…'):shown+='…'
            if shown!=piece:shown=shown[:-1].rstrip()+'...'      # cut by the window: three dots
            painter.drawText(QRectF(x,r.top(),max(0,r.right()-x),r.height()),
                             Qt.AlignmentFlag.AlignVCenter|Qt.AlignmentFlag.AlignLeft,shown)
            if shown!=piece:break
            x+=fm.horizontalAdvance(piece)
        if group:
            # A bracket down the run, in the gap before "@>".
            at=r.left()+3+fm.horizontalAdvance(f'{number:02d} {indent}')+fm.horizontalAdvance(' ')
            top=r.center().y() if group=='first' else full.top()
            bottom=r.center().y() if group=='last' else full.bottom()+1
            pen=painter.pen();pen.setColor(plain if selected else readable(QColor(row_colour(30)),ground));pen.setWidth(2)
            painter.setPen(pen);painter.drawLine(at,top,at,bottom)
            for end in ('first','last'):
                if group==end:painter.drawLine(at,r.center().y(),at+fm.horizontalAdvance(' '),r.center().y())
        if option.state&QStyle.StateFlag.State_HasFocus:
            from PyQt6.QtWidgets import QStyleOptionFocusRect
            focus=QStyleOptionFocusRect();focus.rect=full;focus.palette=pal
            focus.backgroundColor=ground;focus.state=option.state
            widget=option.widget
            (widget.style() if widget else self.parent().style()).drawPrimitive(
                QStyle.PrimitiveElement.PE_FrameFocusRect,focus,painter,widget)
        painter.restore()
    def _paint_code(self,painter,option,index,in_comment):
        from PyQt6.QtWidgets import QStyleOptionViewItem
        blank=QStyleOptionViewItem(option);self.initStyleOption(blank,index)
        line,blank.text=blank.text,''
        widget=option.widget
        style=widget.style() if widget else self.parent().style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem,blank,painter,widget)
        modern=not theme.is_grey() and theme.current_theme() in ('modern','modern_bright','modern_pink')
        plain=QColor(theme.colours()['text']) if modern else option.palette.text().color()
        painter.save();painter.setFont(option.font)
        c_syntax.paint_line(painter,option.rect,option.fontMetrics,line,in_comment,plain)
        painter.restore()
    def sizeHint(self,option,index):
        parts=self._parts(index)
        if index.data(CODE_ROLE) is not None:
            size=super().sizeHint(option,index)
            size.setWidth(10);size.setHeight(script_blocks.line_height(option.fontMetrics))
            return size
        size=super().sizeHint(option,index)
        if parts:
            size.setWidth(10)          # rows take the list's width; paint() shortens what does not fit
        block=index.data(script_blocks.BLOCK_ROLE)
        size.setHeight(script_blocks.line_height(option.fontMetrics)*(1+len(block or ())))
        return size
    def helpEvent(self,event,view,option,index):
        """A block row's tooltip says exactly what its words stand for."""
        block=index.data(script_blocks.BLOCK_ROLE) if index.isValid() else None
        row=script_blocks.row_at(block,option.rect,option.fontMetrics,event.pos().y()) if block else None
        if row is None:return super().helpEvent(event,view,option,index)
        from PyQt6.QtWidgets import QToolTip
        if row.tip:QToolTip.showText(event.globalPos(),row.tip,view)
        else:QToolTip.hideText()
        return True


class EventCommandDialog(QDialog):
    """RPG Maker's Event Command window: a tab per kind of command, each a
    two-column grid of buttons. Clicking one picks it."""
    GROUPS = ((N_('Message'),(0,1,40)),(N_('Sound'),(46,47,11,N_('End conversation music'))),
              (N_('Wait'),(5,6,7,8,9,10,N_('Wait: message to close'),N_('Wait: quest display to finish'))),
              (N_('Flow / Progress'),(12,'If event state…','If area progress…')),(N_('Animation'),(30,)),
              (N_('Move / Turn'),('Move / Turn…',)),(N_('Camera'),(22,23,24)))
    last_tab = 0
    def __init__(self,parent,choices,title=N_('Event Command')):
        super().__init__(parent);self.setWindowTitle(_tr(title));self.choice=None
        layout=QVBoxLayout(self);self.tabs=QTabWidget();layout.addWidget(self.tabs)
        by_key={}
        for label,data in choices:
            by_key.setdefault(label if isinstance(data,tuple) else data,(label,data))
        used=set()
        for name,keys in self.GROUPS:
            picked=[by_key[k] for k in keys if k in by_key]
            used.update(k for k in keys if k in by_key)
            if picked:self._page(_tr(name),picked)
        rest=[v for k,v in by_key.items() if k not in used]
        if rest:self._page(_tr('Other'),rest)
        self.tabs.setCurrentIndex(min(EventCommandDialog.last_tab,self.tabs.count()-1))
        row=QHBoxLayout();row.addStretch()
        cancel=QPushButton(_tr('Cancel'));cancel.setFixedWidth(88);cancel.clicked.connect(self.reject)
        row.addWidget(cancel);layout.addLayout(row)
    def _page(self,name,picked):
        page=QWidget();grid=QGridLayout(page);grid.setSpacing(0);grid.setContentsMargins(6,6,6,6)
        rows=(len(picked)+1)//2
        for n,(label,data) in enumerate(picked):
            b=QPushButton(_tr(label));b.setMinimumSize(180,24)
            b.clicked.connect(lambda _=False,d=data:self.pick(d))
            grid.addWidget(b,n%rows,n//rows)
        grid.setRowStretch(rows,1)
        self.tabs.addTab(page,name)
    def pick(self,data):
        self.choice=data;EventCommandDialog.last_tab=self.tabs.currentIndex();self.accept()


class MoveTurnDialog(QDialog):
    """The Move / Turn action: who moves or turns, then how."""
    def __init__(self,parent,command=None):
        super().__init__(parent);self.setWindowTitle(_tr('Move / Turn'));self.choice=None
        layout=QVBoxLayout(self);form=QFormLayout();layout.addLayout(form)
        self.who=QComboBox();self.what=QComboBox()
        for who in dict.fromkeys(w for w,_a,_o,_v in script.MOVE_TURN):self.who.addItem(_tr(who),who)
        form.addRow(_tr('Who'),self.who);form.addRow(_tr('What'),self.what)
        self.who.currentIndexChanged.connect(self.fill)
        key=script.move_turn_key(command) if command is not None else None
        if key:self.who.setCurrentIndex(self.who.findData(key[0]))
        self.fill()
        if key:self.what.setCurrentIndex(self.what.findData(key[1]))
        note=QLabel(_tr('Only combinations the game has a command for are offered. Positions and angles are set afterwards in the '
                    'command’s parameters.'));note.setWordWrap(True);layout.addWidget(note)
        row=QHBoxLayout();row.addStretch()
        ok=QPushButton(_tr('OK'));ok.setDefault(True);ok.clicked.connect(self.accept)
        cancel=QPushButton(_tr('Cancel'));cancel.clicked.connect(self.reject)
        row.addWidget(ok);row.addWidget(cancel);layout.addLayout(row)
    def fill(self):
        self.what.clear()
        for who,what,_op,_values in script.MOVE_TURN:
            if who==self.who.currentData():self.what.addItem(_tr(what),what)
    def accept(self):
        for who,what,op,values in script.MOVE_TURN:
            if who==self.who.currentData() and what==self.what.currentData():self.choice=(op,tuple(values));break
        super().accept()


class ConditionEditDialog(QDialog):
    """One page condition, chosen from lists: what Tomba carries (the game's item
    list), a quest event (its title list and a state), a story byte, or which NPC
    of its kind this is. `.test` is the result."""
    KINDS=(('item',N_('Tomba carries an item')),('using',N_('Tomba is using an item')),('contact',N_('A used item has touched this NPC')),
           ('event',N_('A quest event')),('progress',N_('A story progress byte')),('variant',N_('Which NPC this is (variant)')))
    HOW=(N_('has at least'),N_('has at most'),N_('has exactly'),N_('has none'))
    STATES=(N_('is not started'),N_('has started'),N_('is cleared'),N_('is not cleared'),N_('is exactly step'),N_('is at least step'),N_('is at most step'))
    def __init__(self,parent,test=None,kind='item',variant=None):
        super().__init__(parent);self.setWindowTitle(_tr('Condition'));self.resize(480,260)
        layout=QVBoxLayout(self);form=QFormLayout();layout.addLayout(form)
        self.kind=QComboBox()
        for key,text in self.KINDS:self.kind.addItem(_tr(text),key)
        form.addRow(_tr('Condition'),self.kind)
        self.stack=QStackedWidget();layout.addWidget(self.stack)
        def page(*rows):
            box=QWidget();inner=QFormLayout(box);inner.setContentsMargins(0,0,0,0)
            for label,widget in rows:inner.addRow(label,widget)
            self.stack.addWidget(box)
        def names_combo(names,count):
            combo=QComboBox();combo.setEditable(True);combo.setMaxVisibleItems(24);combo.setMinimumWidth(320)
            for n,name in (sorted(names.items()) if names else [(n,'') for n in range(count)]):
                combo.addItem(f'{n} - {name}' if name else str(n),n)
            return combo
        spin=lambda low,high,value=0:(lambda b:(b.setRange(low,high),b.setValue(value),b)[2])(QSpinBox())
        self.item=names_combo(script._names.get('items',{}),256)
        self.how=QComboBox();self.how.addItems([_tr(t) for t in self.HOW]);self.count=spin(0,255,1)
        page((_tr('Item'),self.item),(_tr('Tomba'),self.how),(_tr('How many'),self.count))
        self.used=names_combo(script._names.get('items',{}),256)
        self.usedhow=QComboBox();self.usedhow.addItems((_tr('is the item he is using'),_tr('is not the item he is using')))
        page((_tr('Item'),self.used),(_tr('This'),self.usedhow))
        self.touch=QComboBox();self.touch.addItems((_tr('has touched this NPC (it reacts)'),_tr('has not touched this NPC')))
        page((_tr('A used item'),self.touch))
        self.event=names_combo(script._names.get('events',{}),139)
        self.state=QComboBox();self.state.addItems([_tr(t) for t in self.STATES]);self.step=spin(1,254,1)
        page((_tr('Event'),self.event),(_tr('The event'),self.state),(_tr('Step'),self.step))
        self.byte=spin(0,255);self.rel=QComboBox();self.rel.addItems((_tr('equal to'),_tr('not equal to'),_tr('at least'),_tr('at most')));self.value=spin(0,255)
        page((_tr('Progress byte number'),self.byte),(_tr('The byte is'),self.rel),(_tr('Value'),self.value))
        self.variant=spin(0,255,variant if variant is not None else 0)
        page((_tr('Scene-record variant'),self.variant))
        self.kind.currentIndexChanged.connect(self.stack.setCurrentIndex)
        self.how.currentIndexChanged.connect(lambda i:self.count.setEnabled(i!=3))
        self.state.currentIndexChanged.connect(lambda i:self.step.setEnabled(i>=4))
        buttons=QHBoxLayout();buttons.addStretch()
        ok=QPushButton(_tr('OK'));ok.setDefault(True);ok.clicked.connect(self.accept)
        cancel=QPushButton(_tr('Cancel'));cancel.clicked.connect(self.reject)
        buttons.addWidget(ok);buttons.addWidget(cancel);layout.addLayout(buttons)
        self._load(test,kind);self.step.setEnabled(self.state.currentIndex()>=4);self.count.setEnabled(self.how.currentIndex()!=3)
    def _select(self,combo,number):
        i=combo.findData(number)
        if i>=0:combo.setCurrentIndex(i)
        else:combo.setEditText(str(number))
    def _number(self,combo):
        data=combo.itemData(combo.currentIndex()) if combo.currentText()==combo.itemText(combo.currentIndex()) else None
        if data is not None:return data
        digits=''.join(ch for ch in combo.currentText().split('-')[0] if ch.isdigit())
        return int(digits) if digits else 0
    def _load(self,test,kind):
        if test is not None:kind=test['kind']
        if kind=='used':kind='using'
        self.kind.setCurrentIndex(max(0,[k for k,_ in self.KINDS].index(kind)));self.stack.setCurrentIndex(self.kind.currentIndex())
        if test is None:return
        op,value,index=test['op'],test['value'],test['index']
        if kind=='item':
            self._select(self.item,index)
            if value==0 and op in ('le','eq'):self.how.setCurrentIndex(3)
            else:self.how.setCurrentIndex({'ge':0,'le':1,'eq':2}.get(op,2));self.count.setValue(value)
        elif kind in ('using','used'):
            self._select(self.used,value if test['kind']=='used' else 0);self.usedhow.setCurrentIndex(1 if (test['kind']=='used' and op=='ne') else 0)
        elif kind=='contact':
            self.touch.setCurrentIndex(1 if op=='ne' else 0)
        elif kind=='event':
            self._select(self.event,index)
            state={('eq',0):0,('ne',0):1,('eq',255):2,('ne',255):3}.get((op,value))
            if state is None:
                state={'eq':4,'ge':5,'le':6}.get(op,4);self.step.setValue(max(1,min(254,value)))
            self.state.setCurrentIndex(state)
        elif kind=='progress':
            self.byte.setValue(index);self.rel.setCurrentIndex({'eq':0,'ne':1,'ge':2,'le':3}[op]);self.value.setValue(value)
        else:self.variant.setValue(value)
    @property
    def test(self):
        kind=self.kind.currentData()
        if kind=='using':return dict(kind='used',index=0,op=('eq','ne')[self.usedhow.currentIndex()],value=self._number(self.used))
        if kind=='contact':return dict(kind='contact',index=0,op=('eq','ne')[self.touch.currentIndex()],value=2)
        if kind=='item':
            how=self.how.currentIndex();index=self._number(self.item)
            if how==3:return dict(kind='item',index=index,op='eq',value=0)
            return dict(kind='item',index=index,op=('ge','le','eq')[how],value=self.count.value())
        if kind=='event':
            state=self.state.currentIndex();index=self._number(self.event)
            fixed=((('eq',0),('ne',0),('eq',255),('ne',255)))
            if state<4:return dict(kind='event',index=index,op=fixed[state][0],value=fixed[state][1])
            return dict(kind='event',index=index,op=('eq','ge','le')[state-4],value=self.step.value())
        if kind=='progress':
            return dict(kind='progress',index=self.byte.value(),op=('eq','ne','ge','le')[self.rel.currentIndex()],value=self.value.value())
        return dict(kind='variant',index=0,op='eq',value=self.variant.value())


class PageConditionDialog(QDialog):
    """"Run this page only if ..." - Tomba has an item, an event is in some state,
    a story byte has a value, the NPC is a given variant. All must hold; when they
    do not, the NPC runs the page it ran before (the Else). With `tests` given it
    changes the conditions of a page already made."""
    def __init__(self,parent,variant=None,tests=None):
        super().__init__(parent);self.setWindowTitle(_tr('Page conditions'));self.resize(560,420);self.variant=variant
        layout=QVBoxLayout(self)
        editing=tests is not None
        note=QLabel((_tr('This page runs only when ALL of these are true. Otherwise the NPC runs the page it ran before (the “Else”). '
                     'Double-click a condition to change it.')) if editing else
                    (_tr('A copy of this page will run only when ALL of these are true. Otherwise the NPC runs what it ran before '
                     '(the “Else”). Edit the copy and the original separately afterwards.')))
        note.setWordWrap(True);layout.addWidget(note)
        self.list=QListWidget();layout.addWidget(self.list,1)
        self.list.itemDoubleClicked.connect(lambda _item:self.edit())
        row=QHBoxLayout()
        for text,kind in ((_tr('Tomba has item…'),'item'),(_tr('Tomba is using item…'),'using'),(_tr('Item touched this NPC…'),'contact'),
                          (_tr('Event…'),'event'),(_tr('Story progress…'),'progress'),(_tr('This NPC is variant…'),'variant')):
            b=QPushButton(text);b.clicked.connect(lambda _=False,k=kind:self.add(k));row.addWidget(b)
        layout.addLayout(row)
        row=QHBoxLayout()
        change=QPushButton(_tr('Change selected…'));change.clicked.connect(self.edit);row.addWidget(change)
        remove=QPushButton(_tr('Remove selected'));remove.clicked.connect(self.remove)
        row.addWidget(remove);row.addStretch()
        ok=QPushButton(_tr('OK'));ok.setDefault(True);ok.clicked.connect(self.accept)
        cancel=QPushButton(_tr('Cancel'));cancel.clicked.connect(self.reject)
        row.addWidget(ok);row.addWidget(cancel);layout.addLayout(row)
        for test in tests or ():self._add(test)
    @property
    def tests(self):
        return [self.list.item(n).data(Qt.ItemDataRole.UserRole) for n in range(self.list.count())]
    def _add(self,test):
        item=QListWidgetItem(script.test_text(test));item.setData(Qt.ItemDataRole.UserRole,test);self.list.addItem(item)
    def remove(self):
        for item in self.list.selectedItems():self.list.takeItem(self.list.row(item))
    def add(self,kind):
        dialog=ConditionEditDialog(self,kind=kind,variant=self.variant)
        if not dialog.exec():return
        test=dialog.test
        # An item id stays in src_LastUsedItem after the item is used: say he is using one right now as well.
        if test['kind']=='used' and test['op']=='eq' and not any(t['kind']=='using' for t in self.tests):
            self._add(dict(kind='using',index=0,op='ne',value=0))
        self._add(test)
    def edit(self):
        item=self.list.currentItem()
        if item is None:return
        dialog=ConditionEditDialog(self,item.data(Qt.ItemDataRole.UserRole),variant=self.variant)
        if dialog.exec():
            test=dialog.test;item.setData(Qt.ItemDataRole.UserRole,test);item.setText(script.test_text(test))


class LogicDialog(QDialog):
    """How an NPC's native code decides what runs, as If / Then: the tests on
    the way to each page (outermost first), merged into a tree, with what the
    page does at the end. Double-click a page to open it."""
    def __init__(self,editor):
        super().__init__(editor);self.setWindowTitle(_tr('NPC logic - which page runs when'));self.resize(900,640)
        self.choice=None
        layout=QVBoxLayout(self)
        note=QLabel(_tr('Read from this NPC’s native code. Each branch is a test the code makes before it starts a page; '
                    'a “?” is a value the editor cannot work out. Pages for other NPCs of the same handler are included '
                    'unless hidden.'));note.setWordWrap(True);layout.addWidget(note)
        self.tree=QTreeWidget();self.tree.setHeaderLabels([_tr('If … then …'),_tr('Rows')]);self.tree.setColumnWidth(0,700)
        layout.addWidget(self.tree,1)
        self.tree.itemDoubleClicked.connect(self._open)
        close=QPushButton(_tr('Close'));close.clicked.connect(self.reject)
        row=QHBoxLayout();row.addStretch();row.addWidget(close);layout.addLayout(row)
        self._build(editor)
        self.tree.expandAll()
    def _gist(self,editor,n,binding):
        try:nodes=script.read_graph(script.reader(editor.exe,editor.overlay),binding.script)
        except ValueError:return _tr('Page {0}').format(n+1),0
        parts=[]
        for c in nodes:
            if c.opcode in (0,1,62,18,19,40,41) or (c.opcode in (5,6,9,10,40) and not parts):
                parts.append(editor.describe(c)[:90])
            if len(parts)>=3:break
        return _tr('Page {0}: ').format(n+1)+(' / '.join(parts) if parts else editor.describe(nodes[0])[:90] if nodes else ''),len(nodes)
    def _build(self,editor):
        nodes={}
        for n,binding in enumerate(editor.bindings):
            if binding.table:continue
            if n in getattr(editor,'_other_pages',set()) and not editor.show_others.isChecked():continue
            path=list(reversed(editor._page_conditions(binding)))
            parent=self.tree.invisibleRootItem();key=()
            for test in path:
                key+=(test,)
                if key not in nodes:
                    item=QTreeWidgetItem(parent,['If '+script.plain_condition(test),''])
                    f=item.font(0);f.setBold(True);item.setFont(0,f);nodes[key]=item
                parent=nodes[key]
            text,count=self._gist(editor,n,binding)
            leaf=QTreeWidgetItem(parent,[('→ ' if path else 'Always → ')+text,str(count)]);leaf.setData(0,Qt.ItemDataRole.UserRole,n)
    def _open(self,item,_column):
        n=item.data(0,Qt.ItemDataRole.UserRole)
        if n is not None:self.choice=n;self.accept()


class DragSpinBox(QSpinBox):
    """A number field you can also drag: press in it and move the mouse up
    (more) or down (less), a step per few pixels - Shift for ten. A click
    without moving edits as usual."""
    PIXELS = 4
    def __init__(self,*args):
        super().__init__(*args);self._drag=None
        self.lineEdit().installEventFilter(self)
        self.setToolTip(_tr('Drag up or down to change it (Shift: x10), or type a value.'))
    def eventFilter(self,watched,event):
        from PyQt6.QtCore import QEvent
        kind=event.type()
        if kind==QEvent.Type.MouseButtonPress and event.button()==Qt.MouseButton.LeftButton and self.isEnabled():
            self._drag=(event.globalPosition().y(),self.value(),False)
        elif kind==QEvent.Type.MouseMove and self._drag is not None:
            y,start,moved=self._drag
            delta=int((y-event.globalPosition().y())/self.PIXELS)
            if delta or moved:
                step=10 if event.modifiers()&Qt.KeyboardModifier.ShiftModifier else 1
                self._drag=(y,start,True);self.lineEdit().setCursor(Qt.CursorShape.SizeVerCursor)
                self.setValue(start+delta*step);return True
        elif kind==QEvent.Type.MouseButtonRelease and self._drag is not None:
            moved=self._drag[2];self._drag=None;self.lineEdit().unsetCursor()
            if moved:return True
        return super().eventFilter(watched,event)


class BlockDecode(VoiceDecode):
    def __init__(self,scene,instance,command,animations,conversation,parent):
        QObject.__init__(self,parent);self.args=(scene,instance,deepcopy(command),animations,conversation);self.worker=None
    def run(self):
        try:
            from game.block_preview import simulate
            self.emit_result((simulate(*self.args),None))
        except Exception as exc:self.emit_result((None,str(exc)))

class CommandDialog(QDialog):
    """Editing one command: its parameters, then only the panes it needs
    (the line and its voice, the model and its animation, the path, the
    native code). OK keeps the edits, Cancel puts the command back."""
    def __init__(self,editor):
        super().__init__(editor);self.setWindowTitle(_tr('Edit Command'));self.resize(980,700)
        layout=QVBoxLayout(self)
        self.title=QLabel();self.title.setWordWrap(True)
        font=self.title.font();font.setBold(True);self.title.setFont(font)
        layout.addWidget(self.title)
        self.body=QVBoxLayout();layout.addLayout(self.body,1)
        row=QHBoxLayout();row.addStretch()
        ok=QPushButton(_tr('OK'));ok.setFixedWidth(88);ok.setDefault(True);ok.clicked.connect(self.accept)
        cancel=QPushButton(_tr('Cancel'));cancel.setFixedWidth(88);cancel.clicked.connect(self.reject)
        row.addWidget(ok);row.addWidget(cancel);layout.addLayout(row)

    def showEvent(self,event):
        super().showEvent(event)
        # The model viewers inside were built hidden and are shown with the dialog; a GL surface not yet painted
        # since then can show whatever was last in video memory (a shrunken picture of this very window).
        # Repaint every one a moment after the dialog is up, and again once it has settled.
        from PyQt6.QtOpenGLWidgets import QOpenGLWidget
        for delay in (0,60,250):
            QTimer.singleShot(delay,lambda:[w.update() for w in self.findChildren(QOpenGLWidget)])


class ShowTextDialog(QDialog):
    """RPG Maker's Show Text window: the line itself, edited in place.
    'Choose line…' picks another entry of the area's TXTD."""
    def __init__(self,parent,bank,master,entry,title=N_('Show Text')):
        super().__init__(parent);self.setWindowTitle(title);self.resize(520,220)
        self.bank,self.master,self.entry=bank,master,entry
        layout=QVBoxLayout(self)
        self.where=QLabel();layout.addWidget(self.where)
        self.text=QPlainTextEdit();self.text.setFont(QFont('Consolas',10));layout.addWidget(self.text,1)
        row=QHBoxLayout()
        pick=QPushButton(_tr('Choose line…'));pick.clicked.connect(self.choose);row.addWidget(pick);row.addStretch()
        ok=QPushButton(_tr('OK'));ok.setFixedWidth(88);ok.clicked.connect(self.accept)
        cancel=QPushButton(_tr('Cancel'));cancel.setFixedWidth(88);cancel.clicked.connect(self.reject)
        row.addWidget(ok);row.addWidget(cancel);layout.addLayout(row)
        self.show_entry()
    def show_entry(self):
        self.where.setText(_tr('Dialogue {0}, entry {1} - control codes like {{$END}} stay as written.').format(self.master, self.entry))
        self.text.setPlainText(self.bank['entries'][self.master]['entries'][self.entry]['text'])
    def choose(self):
        picker=DialoguePicker(self,self.bank,self.master,self.entry)
        if picker.exec() and picker.chosen() is not None:
            self.master,self.entry=picker.chosen();self.show_entry()


class MessagePicker(QDialog):
    """Choose one of the resident System messages (command 40, modes 0/1)."""
    def __init__(self,parent,messages,current=0):
        super().__init__(parent);self.setWindowTitle(_tr('Choose system message'));self.resize(560,460)
        layout=QVBoxLayout(self);self.list=QListWidget();layout.addWidget(self.list,1)
        for n,text in enumerate(messages):self.list.addItem(f'{n:3d}  '+plain_line(text))
        if 0<=current<len(messages):self.list.setCurrentRow(current)
        self.list.itemDoubleClicked.connect(lambda *_:self.accept())
        row=QHBoxLayout();row.addStretch()
        ok=QPushButton(_tr('OK'));ok.clicked.connect(self.accept);cancel=QPushButton(_tr('Cancel'));cancel.clicked.connect(self.reject)
        row.addWidget(ok);row.addWidget(cancel);layout.addLayout(row)


class DialoguePicker(QDialog):
    """Choose a dialogue master and entry from the area's TXTD."""
    def __init__(self,parent,bank,master=None,entry=None):
        super().__init__(parent);self.setWindowTitle(_tr('Choose dialogue'));self.resize(720,520)
        self.bank=bank;layout=QVBoxLayout(self)
        self.masters=QComboBox()
        for n,m in enumerate(bank['entries']):
            first=next((plain_line(e['text']) for e in m['entries'] if plain_line(e['text'])),'')
            self.masters.addItem(_tr('Dialogue {0} ({1} entries) - {2}').format(n, len(m["entries"]), first[:50]),n)
        layout.addWidget(self.masters)
        self.entries=QListWidget();layout.addWidget(self.entries,1)
        self.text=QPlainTextEdit();self.text.setReadOnly(True);self.text.setMaximumHeight(110);layout.addWidget(self.text)
        row=QHBoxLayout();row.addStretch()
        ok=QPushButton(_tr('Use this line'));ok.clicked.connect(self.accept);cancel=QPushButton(_tr('Cancel'));cancel.clicked.connect(self.reject)
        row.addWidget(ok);row.addWidget(cancel);layout.addLayout(row)
        self.masters.currentIndexChanged.connect(self.fill)
        self.entries.currentRowChanged.connect(self.show_line)
        self.entries.itemDoubleClicked.connect(lambda *_:self.accept())
        if master is not None and 0<=master<self.masters.count():self.masters.setCurrentIndex(master)
        self.fill(self.masters.currentIndex())
        if entry is not None and 0<=entry<self.entries.count():self.entries.setCurrentRow(entry)
    def fill(self,index):
        self.entries.clear()
        for n,e in enumerate(self.bank['entries'][index]['entries'] if index>=0 else ()):
            self.entries.addItem(f'{n:3d}  '+plain_line(e['text']))
        self.entries.setCurrentRow(0)
    def show_line(self,row):
        m=self.masters.currentIndex()
        entries=self.bank['entries'][m]['entries'] if m>=0 else []
        self.text.setPlainText(entries[row]['text'] if 0<=row<len(entries) else '')
    def chosen(self):
        if self.masters.currentIndex()<0 or self.entries.currentRow()<0:return None
        return self.masters.currentData(),self.entries.currentRow()


class TombaDecode(VoiceDecode):
    def __init__(self,scene,animation,parent):
        QObject.__init__(self,parent);self.args=(scene,animation);self.worker=None
    def run(self):
        try:
            from game.event_preview import tomba_frames
            self.emit_result(tomba_frames(*self.args))
        except Exception as exc:self.emit_result(str(exc))

class FramesDecode(VoiceDecode):
    """Frames for the viewport: the entity's animation N or Zippo's."""
    def __init__(self,scene,instance,animation,who,animations,parent,previous=None,blend=0):
        QObject.__init__(self,parent);self.args=(scene,instance,animation,who,animations,previous,blend);self.worker=None
    def run(self):
        scene,instance,animation,who,animations,previous,blend=self.args
        try:
            from game import event_preview
            if who=='zippo':
                frames,loop,origin,yaw=event_preview.zippo_frames(scene,animation,previous=previous,blend=blend)
            else:
                command=script.Command(0,__import__('struct').pack('<Hhhh',30,0,animation,0))
                frames,_note,loop=event_preview.animation_frames(scene,instance,command,animations=animations,
                                                                 previous=previous,blend=blend)
                origin=yaw=None
            self.emit_result((frames,loop,'',origin,yaw))
        except Exception as exc:self.emit_result(([],None,str(exc),None,None))


class CatalogueDecode(VoiceDecode):
    """The animations an actor's table holds: [(id, ticks, loops)]."""
    def __init__(self,scene,instance,animations,who,parent):
        QObject.__init__(self,parent);self.args=(scene,instance,animations,who);self.worker=None
    def run(self):
        scene,instance,animations,who=self.args
        try:
            from game.event_preview import animation_catalogue
            self.emit_result((who,animation_catalogue(scene,instance,animations,who),''))
        except Exception as exc:self.emit_result((who,[],str(exc)))


class ProgressDecode(VoiceDecode):
    """Which rows of the area set which area-progress byte."""
    def __init__(self,scene,exe,overlay,parent):
        QObject.__init__(self,parent);self.args=(scene,exe,overlay);self.worker=None
    def run(self):
        try:self.emit_result((script.progress_writers(*self.args),''))
        except Exception as exc:self.emit_result(({},str(exc)))


class ConditionsDecode(VoiceDecode):
    """The tests on the way to every page of a handler, worked out together."""
    def __init__(self,exe,overlay,handler,callers,parent):
        QObject.__init__(self,parent);self.args=(exe,overlay,handler,callers);self.worker=None
    def run(self):
        exe,overlay,handler,callers=self.args;out={}
        try:
            flow=script.Flow(exe,overlay,handler);memo={}
            for caller in callers:
                try:out[caller]=script.page_conditions(exe,overlay,handler,caller,flow=flow,memo=memo)
                except (ValueError,IndexError,KeyError) as exc:out[caller]=[_tr('Not read: {0}').format(exc)]
        except Exception:pass
        self.emit_result(out)


class CameraDecode(VoiceDecode):
    def __init__(self,scene,nodes,row,tomba,parent):
        QObject.__init__(self,parent);self.args=(scene,deepcopy(nodes),row,tomba);self.worker=None
    def run(self):
        try:
            from game.event_preview import camera_path
            self.emit_result(camera_path(*self.args))
        except Exception as exc:self.emit_result(([],str(exc)))


def plain_line(text):
    """A dialogue entry on one line: control codes ({$...}) and line breaks
    become spaces, so the text after a break is kept, not dropped."""
    import re
    return ' '.join(re.sub(r'\{\$[^}]*\}',' ',text.replace('\n',' ')).split())


def baked_facing(assembly):
    """(pose yaw, facing) in game units for a simulated actor's pose, or None.
    Its parts were read turned the way the game turned it: the root part's
    matrix angle is the actor's +0x56 yaw (checked on A00/A01/A06 actors),
    while the pose itself is anchored at `yaw` (0 for scene-spawned NPCs)."""
    import math
    pieces=getattr(assembly,'pieces',None)
    if not pieces:return None
    m=pieces[0].matrix
    facing=int(round(math.degrees(math.atan2(m[0][2],m[0][0]))*4096/360))&0xfff
    return getattr(assembly,'yaw',0),facing


def yaw_toward(source,target):
    """Game yaw (4096 = 360°) from `source` to `target`, both (x, height,
    depth): ratan2(source depth - target depth, target x - source x), as
    f_RunScriptedActorFaceTombaSequence turns an actor."""
    import math
    return int(round(math.atan2(source[2]-target[2],target[0]-source[0])*4096/(2*math.pi)))&0xfff


import numpy as np
from game import actor_sim


# The stand-in Tomba's model id in the level scene: past any real trail id.
TOMBA_MODEL = actor_sim.TRAIL_ID + 0xFFF0


class ViewportPreview(QObject):
    """Shows actions in the level viewport. Display only: no record is
    written and nothing is marked as changed.

    Single-row mode plays the selected row and puts everything back.
    Simulation (timeline) mode leaves the entity and camera as the events
    up to the selected row leave them; reset() puts back what was there
    before the editor touched anything (on close, and before applying)."""
    FPS = 30
    def __init__(self,editor):
        super().__init__(editor)
        self.editor=editor;self.timer=QTimer(self);self.timer.setInterval(16)
        self.timer.timeout.connect(self.step);self.track=None;self.clock=None
        self.base=None;self.base_game=None;self.timeline=False
        # The stand-in Tomba: drawn as a posed wireframe with the markers.
        self.tomba=None;self.tomba_timer=QTimer(self);self.tomba_timer.setInterval(33)
        self.tomba_timer.timeout.connect(self._tomba_tick)
    def viewer(self):
        return getattr(self.editor.panel,'viewer',None)
    def _shown(self):
        viewer=self.viewer();instance=self.editor.instance
        return viewer is not None and any(i is instance for i in getattr(viewer,'instances',()))
    def _save_base(self):
        """What to put back: the entity and the camera before any preview."""
        if self.base is not None:return
        viewer=self.viewer();instance=self.editor.instance
        c=getattr(viewer,'camera_controls',None)
        try:self.base_game=tuple(float(v) for v in instance.game_position)
        except (AttributeError,TypeError):self.base_game=None
        self.base=((getattr(instance,'x',None),getattr(instance,'y',None),getattr(instance,'z',None),getattr(instance,'angle',None)),
                   None if c is None else (c.camera_x,c.camera_y,c.camera_z,c.camera_angle_h,c.camera_angle_v,c.orbit_distance))
        try:self._split_scenery()
        except Exception:self.scenery=None
    def _split_scenery(self):
        """What other actors drew with the entity (the chest a man stands on)
        is not the entity: it stays where it is while the entity moves,
        animates or jumps off. Those pieces go to an instance of their own
        for the length of the preview; reset() joins them back."""
        if getattr(self,'scenery',None) is not None:return
        instance=self.editor.instance;viewer=self.viewer();scene=getattr(viewer,'scene',None)
        a=getattr(instance,'assembly',None);owners=list(getattr(a,'owners',None) or ())
        if not owners or not hasattr(scene,'build') or len(owners)!=len(a.pieces):return
        mine=owners[0][0]
        own=[n for n,o in enumerate(owners) if o[0]==mine];rest=[n for n,o in enumerate(owners) if o[0]!=mine]
        if not rest:return
        from copy import copy
        from game.actor_sim import Posed
        pick=lambda keep:[a.pieces[n] for n in keep]
        static=copy(instance)
        static.label=instance.label+_tr(' (stays put)');static.placement=None;static.pickup=None;static.flip=None
        static.flip_frames=();static.follow=None;static.offsets=();static.parts=[];static.spans=[]
        rest_posed=Posed(a.name,a.note,pick(rest),[],a.origin,a.yaw,owners=[owners[n] for n in rest],roll=a.roll,turn=a.turn,pivot=a.pivot,
                         still=tuple({rest.index(n):c for n,c in s.items() if n in rest} for s in a.still))
        static.assembly=rest_posed;static.sources=rest_posed.sources
        static.index=len(scene.instances);scene.instances.append(static)
        saved=dict(instance=static,assembly=a,sources=instance.sources)
        own_posed=Posed(a.name,a.note,pick(own),a.riders,a.origin,a.yaw,owners=[owners[n] for n in own],roll=a.roll,turn=a.turn,pivot=a.pivot,
                        still=tuple({own.index(n):c for n,c in s.items() if n in own} for s in a.still))
        instance.assembly=own_posed;instance.sources=own_posed.sources
        self.scenery=saved
        self._rebuild(viewer)
    def _join_scenery(self):
        s=getattr(self,'scenery',None)
        if s is None:return
        self.scenery=None
        instance=self.editor.instance;viewer=self.viewer();scene=getattr(viewer,'scene',None)
        instance.assembly,instance.sources=s['assembly'],s['sources']
        if scene is not None:
            if s['instance'] in scene.instances:scene.instances.remove(s['instance'])
            self._rebuild(viewer)
    def _refresh(self):
        viewer=self.viewer();instance=self.editor.instance
        try:viewer.refresh_instance(instance.index)
        except Exception:pass
        if hasattr(viewer,'update'):viewer.update()
    def _place(self,point,yaw=None):
        """Stand the entity at `point` facing game yaw `yaw`. A simulated
        pose already carries the actor's own facing, so the instance turns
        by the difference, not by the whole yaw - else it faced away."""
        instance=self.editor.instance
        instance.game_position=tuple(float(v) for v in point)
        if yaw is not None and hasattr(instance,'angle'):
            found=baked_facing(getattr(instance,'assembly',None))
            if found is not None:
                pose_yaw,facing=found;yaw=pose_yaw+yaw-facing
            instance.angle=(yaw&0xfff)*360/4096
        self._refresh()
    def _aim(self,eye,focus):
        """Camera at `eye` looking at `focus`, both in game axes."""
        import math
        from gui.level.level_scene import view_point
        from gui.level.level_viewer import UNIT_SCALE
        e=[v/UNIT_SCALE for v in view_point(eye)];f=[v/UNIT_SCALE for v in view_point(focus)]
        d=[b-a for a,b in zip(e,f)];length=math.sqrt(sum(v*v for v in d)) or 1e-6
        d=[v/length for v in d]
        c=self.viewer().camera_controls;c.stop_glide()
        c.camera_x,c.camera_y,c.camera_z=-e[0],-e[1],-e[2]
        c.camera_angle_v=math.degrees(math.asin(max(-1.0,min(1.0,-d[1]))))
        c.camera_angle_h=math.degrees(math.atan2(d[0],-d[2]))
        c.orbit_distance=length
        self.viewer().update()
    # --- looping animation on the entity, and Zippo ---

    def _anim_timer(self):
        if getattr(self,'anim_timer',None) is None:
            self.anim_timer=QTimer(self);self.anim_timer.setInterval(33)
            self.anim_timer.timeout.connect(self._anim_tick)
        if not self.anim_timer.isActive():self.anim_timer.start()
        return self.anim_timer

    def show_entity_animation(self,frames,loop):
        """Loop `frames` (actor_sim Parts) on the entity where it stands.
        Its own model and pose come back with stop_entity_animation()."""
        if not self._shown() or not frames:return False
        from game.actor_sim import Posed
        from game.actor_assembly import degrees_to_units
        self._save_base()
        instance=self.editor.instance;viewer=self.viewer()
        if getattr(self,'entity',None) is None:
            self.entity=dict(assembly=instance.assembly,sources=instance.sources)
        origin=np.array(self.base_game if self.base_game is not None else instance.game_position,dtype=float)
        yaw=degrees_to_units(self.base[0][3] or 0) if self.base[0][3] is not None else 0
        posed=Posed(instance.label,_tr('Event simulation'),frames[0],[],origin,yaw)
        rebuild=tuple(posed.sources)!=tuple(instance.sources)
        instance.assembly=posed;instance.sources=posed.sources
        self.entity.update(frames=frames,loop=loop,tick=0,posed=posed)
        if rebuild:self._rebuild(viewer)
        else:self._refresh()
        self._anim_timer();return True

    def stop_entity_animation(self):
        e=getattr(self,'entity',None)
        if e is None:return
        self.entity=None
        instance=self.editor.instance;viewer=self.viewer()
        rebuild=tuple(instance.sources)!=tuple(e['sources'])
        instance.assembly,instance.sources=e['assembly'],e['sources']
        if viewer is not None:
            if rebuild:self._rebuild(viewer)
            else:self._refresh()

    def show_zippo(self,position,yaw,frames,loop,origin=(0.0,0.0,0.0),sim_yaw=0):
        """Zippo (area file 16) at `position`, game yaw `yaw`, looping."""
        viewer=self.viewer();scene=getattr(viewer,'scene',None)
        if not self._shown() or position is None or not frames or not hasattr(scene,'build'):return False
        from game.actor_sim import Posed
        from copy import copy
        self._save_base()
        z=getattr(self,'zippo',None)
        # The frames stand Zippo where the emulator did: pose them about that.
        posed=Posed(_tr('Zippo'),_tr('Event simulation'),frames[0],[],np.array(origin,dtype=float),sim_yaw)
        if z is None:
            zippo=copy(self.editor.instance)
            zippo.label=_tr('Zippo (event simulation)');zippo.placement=None;zippo.pickup=None
            zippo.flip=None;zippo.flip_frames=();zippo.follow=None;zippo.offsets=();zippo.parts=[];zippo.spans=[]
            zippo.assembly=posed;zippo.sources=posed.sources
            zippo.index=len(scene.instances);scene.instances.append(zippo)
            self.zippo=z=dict(instance=zippo)
            zippo.game_position=tuple(float(v) for v in position);zippo.angle=yaw*360/4096
            self._rebuild(viewer)
        zippo=z['instance'];zippo.assembly=posed
        zippo.game_position=tuple(float(v) for v in position);zippo.angle=yaw*360/4096
        z.update(frames=frames,loop=loop,tick=0,posed=posed)
        viewer.refresh_instance(zippo.index)
        self._anim_timer();return True

    def hide_zippo(self):
        z=getattr(self,'zippo',None)
        if z is None:return
        self.zippo=None
        viewer=self.viewer();scene=getattr(viewer,'scene',None)
        if scene is not None and z['instance'] in scene.instances:
            scene.instances.remove(z['instance']);self._rebuild(viewer)

    def _anim_tick(self):
        busy=False
        for which in ('entity','zippo'):
            a=getattr(self,which,None)
            if not a or 'frames' not in a:continue
            frames=a['frames']
            if a['tick']+1<len(frames):a['tick']+=1
            elif a['loop'] is not None:a['tick']=a['loop']
            else:continue
            busy=True
            a['posed'].pieces=list(frames[a['tick']])
            index=self.editor.instance.index if which=='entity' else a['instance'].index
            viewer=self.viewer()
            try:
                if hasattr(viewer,'refresh_moving'):viewer.refresh_moving([index])
                else:viewer.refresh_instance(index)
            except Exception:pass
        if not busy and getattr(self,'anim_timer',None) is not None:self.anim_timer.stop()

    def _restore_camera(self):
        if self.base is None or self.base[1] is None:return
        c=self.viewer().camera_controls;c.stop_glide()
        (c.camera_x,c.camera_y,c.camera_z,c.camera_angle_h,c.camera_angle_v,c.orbit_distance)=self.base[1]
        self.viewer().update()

    # --- timeline ---

    def set_timeline(self,on):
        self.timeline=on
        if not on:self.reset()
    def show_state(self,position,yaw):
        """Timeline: stand the entity where the events so far leave it."""
        if not self._shown() or position is None:return False
        self._save_base()
        self._place(position,yaw)
        return True
    def show_camera(self,path,animate):
        """Run a recorded camera path (or jump to its end)."""
        if getattr(self.viewer(),'camera_controls',None) is None or not path:return False
        self._save_base()
        if not animate or len(path)<2:
            self._aim(*path[-1]);return True
        self.track=('path',path,not self.timeline)
        self.clock=None;self._start()
        return True
    def restore_camera(self):
        """Timeline rows before any camera command: the camera as it was."""
        if self.base is not None:self._restore_camera()

    # --- one row ---

    def play(self,nodes,row,tomba=None):
        """Start the selected row's preview; False if it has none here."""
        from game.event_preview import trace
        if self.timeline:self.stop(keep=True)
        else:self.reset()
        if not self._shown():return False
        start=self.editor.start_position()
        if start is None:return False
        c=nodes[row]
        if c.opcode in (31,58,59):
            entries=self.editor.turn_entries(nodes,row)
            if entries:
                # Whoever turns does so by the command's step each tick, as the game turns them.
                self._save_base();self.track=('turns',entries)
                self.editor.status.setText(_tr('Previewing: ')+script.summary(c)+_tr(' - a step a tick, as in the game.'))
                self._start();return True
        steps=[s for s in trace(nodes,row,start) if s[0]==row]
        if not steps:return False
        _,kind,a,b,ticks=steps[-1]
        import numpy as np
        if kind not in ('move','set'):return False
        seconds=0.6 if kind=='set' else min(6.0,max(0.4,(ticks or np.linalg.norm(np.array(b)-np.array(a))/10)/self.FPS))
        self._save_base()
        yaw=self.editor.state_at(nodes,row)[1]
        self.track=('move',np.array(a,dtype=float),np.array(b,dtype=float),seconds,0.8,yaw)
        self.editor.status.setText(_tr('Previewing in the viewport: {0} over {1:.2f} s').format(kind, seconds)
                                   +('.' if self.timeline else _tr(', then back. Nothing is written.')))
        self._start();return True
    def _start(self):
        from PyQt6.QtCore import QElapsedTimer
        self.clock=QElapsedTimer();self.clock.start();self.timer.start()
    def step(self):
        viewer=self.viewer()
        if viewer is None or self.track is None:self.stop();return
        t=self.clock.elapsed()/1000
        kind=self.track[0]
        if kind=='move':
            _,a,b,seconds,hold,yaw=self.track
            f=min(1.0,t/seconds) if seconds else 1.0
            self._place(a+(b-a)*f,yaw if f>=1.0 else None)
            if t>=seconds+(0 if self.timeline else hold):self.stop()
        elif kind=='turn':
            position,yaw,target=self.track[1:4];per_tick=self.track[4] if len(self.track)>4 else 0x100
            turned=min(int(t*self.FPS)*per_tick,0x1000)
            gap=(target-yaw)&0xfff
            if gap>=0x800:gap-=0x1000
            now=target if abs(gap)<=turned else (yaw+(turned if gap>0 else -turned))&0xfff
            self._place(position,now)
            if now==target and t>=(abs(gap)/per_tick)/self.FPS+(0 if self.timeline else 0.8):self.stop()
        elif kind=='turns':
            tick=int(t*self.FPS);done=True;longest=0
            for who,start,target,step,position in self.track[1]:
                gap=(target-start)&0xfff
                if gap>=0x800:gap-=0x1000
                if step<1 or abs(gap)<=step*tick:now=target
                else:now=(start+(step*tick if gap>0 else -step*tick))&0xfff;done=False
                self._apply_yaw(who,now,position)
                longest=max(longest,0 if step<1 else abs(gap)/step)
            if done and t>=longest/self.FPS+(0 if self.timeline else 0.8):self.stop()
        elif kind=='path':
            _,path,restore=self.track
            n=min(int(t*self.FPS),len(path)-1)
            self._aim(*path[n])
            if n>=len(path)-1 and t>=len(path)/self.FPS+(0.8 if restore else 0):self.stop()
    def _apply_yaw(self,who,yaw,position):
        """Turn the entity, Zippo or Tomba stand-in to game yaw `yaw`."""
        if who=='self':
            if position is not None:self._place(position,yaw)
        elif who=='tomba':
            if self.tomba is not None:self.tomba['yaw']=yaw;self._draw_tomba()
        elif who=='zippo':
            z=getattr(self,'zippo',None);viewer=self.viewer()
            if z is not None and viewer is not None:
                z['instance'].angle=yaw*360/4096;viewer.refresh_instance(z['instance'].index)
    def stop(self,keep=False):
        """End the running preview. Outside the timeline the entity and
        camera go back at once; in it they stay where the events put them."""
        self.timer.stop();self.track=None
        if not self.timeline and not keep:self.reset()
    def reset(self):
        """Put back the entity and camera as they were before any preview."""
        self.timer.stop();self.track=None
        if self.base is None:return
        viewer=self.viewer()
        (x,y,z,angle),_=self.base
        instance=self.editor.instance
        if x is not None:instance.x,instance.y,instance.z=x,y,z
        if angle is not None:instance.angle=angle
        self.stop_entity_animation();self.hide_zippo();self._join_scenery()
        if getattr(self,'anim_timer',None) is not None:self.anim_timer.stop()
        if viewer is not None:
            try:viewer.refresh_instance(instance.index)
            except Exception:pass
            # The camera is not put back: where the events (or the user)
            # panned it is where it stays.
        self.base=None;self.base_game=None
        self.hide_tomba()

    # --- stand-in Tomba ---

    def show_tomba(self,position,yaw,result,lift=0.0):
        """Tomba, textured, at `position` (game axes) facing `yaw`, playing
        `result` (event_preview.tomba_frames) and looping where it loops.
        He is a temporary instance of the level scene - the area's own
        Tomba model (IDX trail resource 0) - removed again by reset()."""
        viewer=self.viewer();scene=getattr(viewer,'scene',None)
        if not self._shown() or position is None or not result or not hasattr(scene,'build'):return False
        self._save_base()
        same=self.tomba is not None and self.tomba['result'] is result
        tick=self.tomba['tick'] if same else 0
        if self.tomba is None:
            self.tomba=dict(instance=self._add_tomba(scene,result))
            self._rebuild(viewer)
        elif self.tomba['result'] is not result and self.tomba['result']['by_bone']!=result['by_bone']:
            # Another head or hands: different geometry.
            self.tomba['instance'].sources=tuple((TOMBA_MODEL,g) for g in result['by_bone'])
            self._rebuild(viewer)
        self.tomba.update(position=position,yaw=yaw,result=result,tick=tick,lift=lift)
        self._draw_tomba()
        if len(result['frames'])>1:self.tomba_timer.start()
        else:self.tomba_timer.stop()
        return True
    def _register_tomba(self,scene):
        """Tomba's own SMST (System chunk trail resource 0, as tomba_frames
        poses it) under TOMBA_MODEL - not the area's trail 0, which in most
        areas is some NPC or nothing."""
        if scene.models.get(TOMBA_MODEL) is not None:return
        from formats.models.smst_parser import parse_smst
        idx=getattr(scene,'idx_path',str(Path(scene.dat_path).with_name('TOMBA2.IDX')))
        trail=actor_sim.World._trail(idx,1)
        with open(scene.dat_path,'rb') as source:
            source.seek(trail[0]);raw=source.read(trail[1]-trail[0])
        scene.models[TOMBA_MODEL]=parse_smst(raw,address=trail[0])

    def _add_tomba(self,scene,result):
        from copy import copy
        tomba=copy(self.editor.instance)
        class Assembly:
            name=_tr('Tomba (event simulation)');note=_tr('Event editor stand-in');blends=();riders=();owners=()
            pieces_now=[]
            def pose(self,_state):return self.pieces_now
        self._register_tomba(scene)
        tomba.assembly=Assembly();tomba.sources=tuple((TOMBA_MODEL,g) for g in result['by_bone'])
        tomba.offsets=();tomba.parts=[];tomba.spans=[];tomba.label=_tr('Tomba (event simulation)')
        tomba.placement=None;tomba.pickup=None;tomba.flip=None;tomba.flip_frames=();tomba.follow=None
        tomba.index=len(scene.instances)
        scene.instances.append(tomba)
        return tomba
    def _rebuild(self,viewer):
        """New geometry, same view: selection, hidden rows and camera stay."""
        viewer.scene.__dict__.pop('_built_model',None)
        viewer.model_data=viewer.scene.build()
        viewer.prepare_buffers();viewer.rebuild_markers();viewer._build_selection();viewer.update()
    def hide_tomba(self):
        self.tomba_timer.stop()
        if self.tomba is None:return
        tomba=self.tomba['instance'];self.tomba=None
        viewer=self.viewer();scene=getattr(viewer,'scene',None)
        if scene is not None and tomba in scene.instances:
            scene.instances.remove(tomba)
            self._rebuild(viewer)
    def _draw_tomba(self):
        from game.event_preview import tomba_pieces
        t=self.tomba
        t['instance'].assembly.pieces_now=tomba_pieces(t['result'],t['tick'],t['position'],t['yaw'],t['lift'])
        viewer=self.viewer()
        if hasattr(viewer,'refresh_moving'):viewer.refresh_moving([t['instance'].index])
        else:viewer.refresh_instance(t['instance'].index)
    def _tomba_tick(self):
        t=self.tomba
        if t is None:self.tomba_timer.stop();return
        frames=len(t['result']['frames']);loop=t['result']['loop']
        if t['tick']+1<frames:t['tick']+=1
        elif loop is not None:t['tick']=loop
        else:self.tomba_timer.stop();return
        self._draw_tomba()


class EventEditor(QDialog):
    _SLOT_KEPT={}            # (handler, slot, main, overlay) -> reachable binding identities
    _CONDITIONS_KEPT={}      # (handler, area file) -> the tests on the way to each page, kept between openings
    def __init__(self, panel, instance, handler=None):
        super().__init__(panel)
        self.panel,self.instance=panel,instance
        self.setWindowTitle(_tr('Event Editor - ')+instance.label)
        self.setModal(False);self.setWindowFlag(Qt.WindowType.Window,True)
        self.resize(1320,840)
        self.exe=Path(panel.exe_path).read_bytes()
        self.overlay=Path(panel.scene.overlay_path).read_bytes()
        script.load_names(self.exe,panel.exe_path)
        handler=handler or script.handler_for(panel.scene,instance)
        self.native_handler=handler
        self.bindings=script.discover(self.exe,self.overlay,handler) if handler else []
        self.bindings+=self._conversation_bindings(self.bindings)
        self.originals={}
        self.drafts={}
        self.active=None;self.selected=None
        self.bank=None;self.bank_address=None;self.linked_entry=None;self.voice_job=None
        self.items=None
        self.player=QMediaPlayer(self);self.audio=QAudioOutput(self);self.player.setAudioOutput(self.audio)
        # RPG Maker 2003 event editor layout: Name + page buttons, page
        # tabs, settings on the left, "@>" Contents on the right.
        style=self.style();icon=QStyle.StandardPixmap
        outer=QVBoxLayout(self);outer.setContentsMargins(6,6,6,6);outer.setSpacing(4)
        top=QHBoxLayout();top.setSpacing(6)
        name_box=QGroupBox(_tr('Name'));name_layout=QVBoxLayout(name_box);name_layout.setContentsMargins(6,2,6,6)
        self.name_field=QLineEdit(instance.label);self.name_field.setReadOnly(True);self.name_field.setFixedWidth(240)
        name_layout.addWidget(self.name_field);top.addWidget(name_box)
        def big(text,pixmap,tip):
            b=QPushButton(text);b.setIcon(style.standardIcon(pixmap));b.setMinimumSize(140,30);b.setToolTip(tip)
            top.addWidget(b,0,Qt.AlignmentFlag.AlignBottom);return b
        self.add=big(_tr('Insert Command…'),icon.SP_FileDialogNewFolder,_tr('Insert a command before the selected one (Ins).'))
        self.add.clicked.connect(lambda:self.insert())
        self.revert=big(_tr('Revert Page'),icon.SP_BrowserReload,_tr('Put this page back as it was when the editor opened.'))
        self.revert.clicked.connect(self.revert_page)
        self.undo_button=big(_tr('Undo'),icon.SP_ArrowBack,_tr('Undo the last event edit (Ctrl+Z).'));self.undo_button.clicked.connect(self.undo)
        self.redo_button=big(_tr('Redo'),icon.SP_ArrowForward,_tr('Redo (Ctrl+Y or Ctrl+Shift+Z).'));self.redo_button.clicked.connect(self.redo)
        top.addStretch();outer.addLayout(top)
        # Pages: the native scripts this entity's code loads.
        self.pages=QTabBar();self.pages.setExpanding(False);self.pages.setDrawBase(False)
        self.pages.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu);self.pages.customContextMenuRequested.connect(self.page_tab_menu)
        for n,binding in enumerate(self.bindings):self._add_page_tab(n,binding)
        if not self.bindings:
            self.pages.addTab(_tr('Handler'));self.pages.setTabToolTip(0,_tr('No event script; behaviour is native handler code.'))
        # Tabs flush on a raised pane, as a tab widget draws them.
        paged=QVBoxLayout();paged.setSpacing(0);paged.addWidget(self.pages)
        page_frame=QFrame();page_frame.setFrameShape(QFrame.Shape.Panel);page_frame.setFrameShadow(QFrame.Shadow.Raised)
        page_frame.setLineWidth(2);paged.addWidget(page_frame,1);outer.addLayout(paged,1)
        body=QHBoxLayout(page_frame);body.setContentsMargins(6,6,6,6);body.setSpacing(6)
        left_widget=QWidget();left_widget.setFixedWidth(360);left=QVBoxLayout(left_widget);left.setContentsMargins(0,0,0,0)
        body.addWidget(left_widget)
        # Page: where the script lives.
        page_box=QGroupBox(_tr('Page'));page_form=QFormLayout(page_box)
        self.page_fields={}
        for key,label in (('script',_tr('Script')),('caller',_tr('Loaded at')),('count',_tr('Commands')),('handler',_tr('Handler')),('music',_tr('Music'))):
            field=QLineEdit();field.setReadOnly(True);self.page_fields[key]=field
            if key=='music':
                from gui.level import pixel_icons
                row=QHBoxLayout();row.setSpacing(4);row.addWidget(field,1)
                self.music_player_button=QPushButton();self.music_player_button.setFixedSize(26,22)
                self.music_player_button.setIcon(QIcon(pixel_icons.pixmap('speaker',16)));self.music_player_button.setIconSize(QSize(16,16))     # 1:1 with the grid: no smoothing
                self.music_player_button.setToolTip(_tr('Conversation music: listen to the cues and choose the one this NPC (or every NPC here) starts.'))
                self.music_player_button.clicked.connect(self.open_music_player)
                row.addWidget(self.music_player_button);page_form.addRow(label,row)
            else:page_form.addRow(label,field)
        self.talk_filter=QComboBox();self.talk_filter.setToolTip(_tr('Show only the pages that speak from one dialogue (a shared handler '
            'serves several NPCs, each with its own dialogue). Pages that show no text stay.'))
        self.talk_filter.currentIndexChanged.connect(lambda _=0:self._apply_page_filter())
        page_form.addRow(_tr('Talks from'),self.talk_filter)
        self.show_others=QCheckBox(_tr('Show hidden pages'));self.show_others.toggled.connect(self._apply_page_filter)
        self.show_others.setToolTip(_tr('A handler shared by several NPCs can start pages meant for the others; they are told apart by '
                                    'the scene record’s variant. Tick to show those pages too.'))
        page_form.addRow('',self.show_others)
        self.logic_button=QPushButton(_tr('Event conditions…'));self.logic_button.clicked.connect(self.show_logic)
        self.logic_button.setToolTip(_tr('The tests this NPC’s code makes before it starts each page, as a tree.'))
        page_form.addRow('',self.logic_button)
        self.handler_code_button=QPushButton(_tr('Handler code…'))
        self.handler_code_button.setToolTip(_tr('The code that runs this NPC: the decompiled C (where the project has it) and the disassembly. '
                                            'The dialogue, item and recipe logic that has no page is here.'))
        self.handler_code_button.clicked.connect(self.show_handler_code)
        page_form.addRow('',self.handler_code_button)
        left.addWidget(page_box)
        # RPG Maker's Graphic and Conditions, side by side as there.
        looks=QHBoxLayout();looks.setSpacing(6)
        graphic_box=QGroupBox(_tr('Graphic'));graphic=QVBoxLayout(graphic_box);graphic.setContentsMargins(4,4,4,4)
        from formats.models.smst_viewer import SMSTViewer
        self.avatar=SMSTViewer(graphic_box);self.avatar.spread=False;self.avatar.spread_action.setVisible(False)
        for extra in (self.avatar.toolbar,self.avatar.stats_label,self.avatar.controls_label):extra.hide()
        self.avatar.setFixedSize(112,112);graphic.addWidget(self.avatar)
        looks.addWidget(graphic_box)
        conditions_box=QGroupBox(_tr('Conditions'));conditions=QVBoxLayout(conditions_box);conditions.setContentsMargins(4,4,4,4)
        self.conditions=QListWidget();self.conditions.setWordWrap(True)
        self.conditions.setToolTip(_tr('What the native handler tests before it starts this page - read from its code. '
                                   '“?” is a value set on another path.'))
        conditions.addWidget(self.conditions)
        self.items_label=QLabel();self.items_label.setWordWrap(True)
        self.items_label.setToolTip(_tr('What this NPC’s code does with items, from a static scan of it (docs/npc-item-scan.md lists every area). '
                                    '“Checks” reads the inventory: a test or a display.'))
        conditions.addWidget(self.items_label)
        self.edit_conditions_button=QPushButton(_tr('Change conditions…'));self.edit_conditions_button.setEnabled(False)
        self.edit_conditions_button.setToolTip(_tr('Change when this page runs, from lists of items, events and story bytes. '
                                               'Works on pages made with “Add a copy of this page that runs only if…”; '
                                               'conditions read from the NPC’s own code are shown but are part of that code.'))
        self.edit_conditions_button.clicked.connect(lambda:self._edit_conditions())
        conditions.addWidget(self.edit_conditions_button);looks.addWidget(conditions_box,1)
        left.addLayout(looks)
        # Command: the selected row's parameters and preview.
        command_box=QGroupBox(_tr('Command'));command=QVBoxLayout(command_box)
        self.flow=QLabel();self.flow.setWordWrap(True);command.addWidget(self.flow)
        self.form_widget=QWidget();self.form=QFormLayout(self.form_widget);self.form.setContentsMargins(0,0,0,0)
        command.addWidget(self.form_widget)
        self.raw=QCheckBox(_tr('Edit raw parameters of undecoded actions'))
        self.raw.toggled.connect(lambda _:self.select_action(self.actions.currentRow()))
        command.addWidget(self.raw)
        self.fields=[]
        play_row=QHBoxLayout()
        self.play_button=QPushButton(_tr('Play'));self.play_button.setIcon(style.standardIcon(icon.SP_MediaPlay))
        self.play_button.setToolTip(_tr('Preview the selected action again: moves and camera in the level viewport, text, voice, sound and animation here.'))
        self.play_button.clicked.connect(lambda:self.play_selected(manual=True))
        self.autoplay=QCheckBox(_tr('Autoplay'));self.autoplay.setChecked(True)
        self.autoplay.setToolTip(_tr('Preview each action as soon as it is selected.'))
        self.timeline_box=QCheckBox(_tr('Simulation preview'))
        self.timeline_box.setToolTip(_tr('Timeline: selecting a row leaves the entity and camera as the events up to that row '
                                     'leave them. Closing the editor puts everything back.'))
        self.timeline_box.toggled.connect(self.timeline_toggled)
        self.expand_blocks=QCheckBox(_tr('Expand blocks'));self.expand_blocks.setChecked(True)
        self.expand_blocks.setToolTip(_tr('Show the actions inside each script block (◆). Untick for one line each.'))
        self.expand_blocks.toggled.connect(self.toggle_blocks)
        self.block_player=script_blocks.BlockPlayer(self);self.block_job=None;self._simulated={}
        play_row.addWidget(self.play_button);play_row.addWidget(self.autoplay);play_row.addWidget(self.timeline_box);play_row.addStretch()
        command.addLayout(play_row)
        edit_grid=QGridLayout();edit_grid.setSpacing(4)
        self.add_after=QPushButton(_tr('Insert After…'));self.add_after.clicked.connect(self.insert_after)
        self.remove=QPushButton(_tr('Delete'));self.remove.clicked.connect(self.delete)
        self.up=QPushButton(_tr('Move Up'));self.up.clicked.connect(lambda:self.move(-1))
        self.down=QPushButton(_tr('Move Down'));self.down.clicked.connect(lambda:self.move(1))
        self.edit_button=QPushButton(_tr('Edit…'));self.edit_button.clicked.connect(self.edit_row)
        self.edit_button.setToolTip(_tr('Edit the command: its parameters and previews (double-click or Space).'))
        for n,b in enumerate((self.edit_button,self.add_after,self.remove,self.up,self.down)):edit_grid.addWidget(b,n//2,n%2)
        command.addLayout(edit_grid)
        left.addWidget(command_box);left.addStretch()
        # Contents and the previews that follow the selection.
        right=QSplitter(Qt.Orientation.Vertical);body.addWidget(right,1)
        contents_box=QGroupBox(_tr('Contents'));contents=QVBoxLayout(contents_box);contents.setContentsMargins(4,4,4,4)
        self.actions=QListWidget()
        self.actions.setFont(QFont('Verdana',9) if theme.is_grey() else QFont('Consolas',9))
        self.actions.setItemDelegate(RowDelegate(self.actions))
        self.actions.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.actions.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.actions.customContextMenuRequested.connect(self.row_menu)
        self.actions.itemDoubleClicked.connect(lambda *_:self.edit_row())
        contents.addWidget(self.actions);contents.addWidget(self.expand_blocks);right.addWidget(contents_box)
        preview_box=QGroupBox(_tr('Preview'));preview_layout=QVBoxLayout(preview_box);preview_layout.setContentsMargins(4,4,4,4)
        self.preview_tabs=QTabWidget();preview_layout.addWidget(self.preview_tabs)
        # Editing happens in a popup (CommandDialog): the parameters and
        # previews live there, made now so the GL views are never re-hosted.
        self.command_dialog=CommandDialog(self)
        self.command_dialog.body.addWidget(preview_box,1)
        self.command_dialog.body.insertWidget(0,self.form_widget)
        self.command_dialog.body.insertWidget(1,self.raw)
        text_tab=QWidget();text_layout=QVBoxLayout(text_tab)
        self.preview_tabs.addTab(text_tab,_tr('Dialogue / voice'))
        self.model_tab=QWidget();self.model_layout=QVBoxLayout(self.model_tab)
        self.preview_model_button=QPushButton(_tr('Preview selected entity / action'))
        self.preview_model_button.clicked.connect(self.preview_model_action)
        self.tomba_button=QPushButton(_tr('Play on Tomba'));self.tomba_button.clicked.connect(self.preview_tomba_animation)
        self.tomba_button.setToolTip(_tr('Tomba’s animation from this command, on Tomba’s model.'))
        model_buttons=QHBoxLayout();model_buttons.addWidget(self.preview_model_button,1);model_buttons.addWidget(self.tomba_button,1)
        self.model_layout.addLayout(model_buttons)
        self.model_note=QLabel(_tr('Model previews run only when requested.'));self.model_note.setWordWrap(True)
        self.model_layout.addWidget(self.model_note)
        self.sprite_preview=QLabel();self.sprite_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.model_layout.addWidget(self.sprite_preview)
        # Made now, not on the first preview: a GL widget added to a window
        # already on screen makes Qt recreate the native window, which drops
        # it back where a new window opens.
        from formats.models.smst_viewer import SMSTViewer
        self.model_viewer=SMSTViewer(self.model_tab);self.model_viewer.spread=False
        self.model_viewer.spread_action.setVisible(False);self._vram_set=False
        self.model_layout.addWidget(self.model_viewer,1)
        self.preview_tabs.addTab(self.model_tab,_tr('Model / animation'))
        # Animation on the left, the line and its voice on the right.
        self.preview_tabs.removeTab(self.preview_tabs.indexOf(self.model_tab))
        self.preview_tabs.removeTab(self.preview_tabs.indexOf(text_tab))
        self.both_tab=QSplitter(Qt.Orientation.Horizontal)
        self.both_tab.addWidget(self.model_tab);self.both_tab.addWidget(text_tab);self.both_tab.setSizes([520,460])
        # A page taken out of a tab widget stays hidden; show both in the splitter.
        self.model_tab.show();text_tab.show()
        self.preview_tabs.addTab(self.both_tab,_tr('Model and dialogue'))
        self.path_preview=PathPreview()
        self.preview_tabs.addTab(self.path_preview,_tr('Scene path'))
        code_tab=QWidget();code_layout=QVBoxLayout(code_tab);code_layout.setContentsMargins(0,0,0,0)
        code_bar=QHBoxLayout()
        self.code_edit=QPushButton(_tr('Edit code'));self.code_edit.setCheckable(True)
        self.code_edit.setToolTip(_tr('Edit the instructions shown, in place: a changed line is assembled at its own address.'))
        self.code_edit.toggled.connect(self.edit_code)
        self.code_save=QPushButton(_tr('Save code'));self.code_save.clicked.connect(self.save_code)
        self.code_undo=QPushButton(_tr('Undo'));self.code_redo=QPushButton(_tr('Redo'))
        self.code_discard=QPushButton(_tr('Discard'));self.code_discard.clicked.connect(lambda:self.code_edit.setChecked(False))
        for b in (self.code_edit,self.code_save,self.code_undo,self.code_redo,self.code_discard):code_bar.addWidget(b)
        # One Play button per sound the shown routine makes - see _sound_buttons.
        self.code_sounds=QHBoxLayout();code_bar.addLayout(self.code_sounds)
        code_bar.addStretch();code_layout.addLayout(code_bar)
        self.code_preview=QPlainTextEdit();self.code_preview.setReadOnly(True)
        self.code_preview.setFont(QFont('Consolas',9))
        self.code_preview.setUndoRedoEnabled(True)
        c_syntax.CHighlighter(self.code_preview)
        self.code_undo.clicked.connect(self.code_undo_step);self.code_redo.clicked.connect(self.code_redo_step)
        code_layout.addWidget(self.code_preview,1)
        # Editing: a table where only each instruction's number can change.
        from PyQt6.QtWidgets import QTableWidget,QHeaderView,QAbstractItemView
        self.code_table=QTableWidget(0,3);self.code_table.setHorizontalHeaderLabels([_tr('Address'),_tr('Instruction'),_tr('Value')])
        self.code_table.setFont(QFont('Consolas',9));self.code_table.verticalHeader().setVisible(False)
        self.code_table.horizontalHeader().setSectionResizeMode(1,QHeaderView.ResizeMode.Stretch)
        self.code_table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked|QAbstractItemView.EditTrigger.EditKeyPressed
                                        |QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.code_table.itemChanged.connect(self._code_cell_changed)
        self.code_table.hide();code_layout.addWidget(self.code_table,1)
        self._code_rows=[];self._code_done=[];self._code_undone=[];self._code_replaying=False;self._code_last={}
        self._code_calls=[]
        self.code_tab=code_tab
        self.preview_tabs.addTab(code_tab,_tr('Native code'))
        for b in (self.code_save,self.code_undo,self.code_redo,self.code_discard):b.setEnabled(False)
        self.animation_job=None;self.animation_frames=[];self.animation_tick=0
        self.animation_loop=None;self.animation_kind='actor';self.tomba_job=None;self.camera_job=None;self._tomba_cache={}
        self._field_timer=QTimer(self);self._field_timer.setSingleShot(True);self._field_timer.setInterval(300)
        self._field_timer.timeout.connect(self.refresh_preview)
        self.preview_generation=0
        self.animation_timer=QTimer(self);self.animation_timer.setInterval(33)
        self.animation_timer.timeout.connect(self.advance_animation)
        self.text_choices=QComboBox();self.text_choices.currentIndexChanged.connect(self.choose_text)
        text_layout.addWidget(self.text_choices)
        text_buttons=QHBoxLayout()
        self.pick_text=QPushButton(_tr(_tr('Choose dialogue…')));self.pick_text.clicked.connect(self.choose_for_row)
        self.pick_text.setToolTip(_tr('Pick the dialogue master and entry this action shows, from the area’s TXTD.'))
        self.goto_txtd=QPushButton(_tr('Go to TXTD in IDX'));self.goto_txtd.clicked.connect(self.go_to_txtd)
        self.goto_txtd.setToolTip(_tr('Open this area’s dialogue file in the Indexed View, on this entry.'))
        self.split_text=QPushButton(_tr('Separate text and animation'))
        self.split_text.setToolTip(_tr('Turn this action into Play animation, Show text and Play animation -1 (back to rest) - the same behaviour as separate blocks.'))
        self.split_text.clicked.connect(self.split_presentation)
        self.music_button=QPushButton(_tr('Play music cue'));self.music_button.setIcon(style.standardIcon(icon.SP_MediaPlay))
        self.music_button.clicked.connect(self.play_music)
        for b in (self.pick_text,self.goto_txtd,self.split_text,self.music_button):text_buttons.addWidget(b)
        text_buttons.addStretch();text_layout.addLayout(text_buttons)
        self.pick_text.setEnabled(False);self.goto_txtd.setEnabled(False)
        self.split_text.setEnabled(False);self.music_button.setEnabled(False)
        self.text_preview=QPlainTextEdit()
        self.text_preview.setPlaceholderText(_tr('Select a conversation or message action to see its text.'))
        self.text_preview.setReadOnly(True)
        self.text_preview.setToolTip(_tr('The line this command shows. Edit it here; OK writes it.'))
        text_layout.addWidget(self.text_preview,1)
        voice_row=QHBoxLayout()
        self.play_voice=QPushButton(_tr('Play linked voice'));self.play_voice.clicked.connect(self.decode_voice)
        self.sound_button=QPushButton(_tr('Play action sound'));self.sound_button.clicked.connect(self.play_sound)
        voice_row.addWidget(self.play_voice);voice_row.addWidget(self.sound_button);voice_row.addStretch()
        text_layout.addLayout(voice_row)
        self.play_voice.setEnabled(False);self.sound_button.setEnabled(False)
        # Event Command choices: what Insert offers, labelled as before.
        names={0:_tr('Show text…'),1:_tr('Show text + gesture…'),11:_tr('Start conversation music'),
               36:_tr('This actor: move to a position'),35:_tr('This actor: move along an axis'),17:_tr('This actor: set position'),
               31:_tr('This actor: turn to an angle')}
        self.command_choices=[(_tr(names.get(op,script.LABELS[op])),op) for op in script.INSERTABLE if op not in script.MOVE_TURN_OPS]
        self.command_choices+=[(_tr(label),(op,tuple(values))) for label,op,values in script.INSERT_VARIANTS if op not in script.MOVE_TURN_OPS]
        self.command_choices+=[(_tr('Move / Turn…'),'Move / Turn…')]
        self.command_choices+=[(_tr('If event state…'),'If event state…'),(_tr('If area progress…'),'If area progress…')]
        from PyQt6.QtGui import QKeySequence,QShortcut
        self._undo,self._redo,self._text_session=[],[],None
        for keys,slot in (('Ctrl+Z',self.undo),('Ctrl+Y',self.redo),('Ctrl+Shift+Z',self.redo)):
            shortcut=QShortcut(QKeySequence(keys),self);shortcut.activated.connect(slot)
        for keys,slot in (('Ins',lambda:self.insert()),('Del',self.delete_if_allowed),('Space',self.edit_row),
                          ('Ctrl+Up',lambda:self.move_if_allowed(-1)),('Ctrl+Down',lambda:self.move_if_allowed(1))):
            shortcut=QShortcut(QKeySequence(keys),self.actions);shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(slot)
        # Bottom: shared-write switch, status, OK / Cancel / Apply / Help.
        bottom=QHBoxLayout()
        self.shared=QCheckBox(_tr('Apply shared script binding and dialogue-entry changes'))
        self.shared.setToolTip(_tr('This edits the selected native call site. Other actors that use it receive the same changes.'))
        left_bottom=QVBoxLayout();left_bottom.addWidget(self.shared)
        self.status=QLabel('');self.status.setWordWrap(True);left_bottom.addWidget(self.status)
        bottom.addLayout(left_bottom,1)
        self.ok_button=QPushButton(_tr('OK'));self.ok_button.clicked.connect(self.ok)
        close=QPushButton(_tr('Cancel'));close.clicked.connect(self.reject)
        self.save=QPushButton(_tr('Apply'));self.save.clicked.connect(lambda:self.apply(close=False))
        help_button=QPushButton(_tr('Help'));help_button.clicked.connect(self.show_help)
        for b in (self.ok_button,close,self.save,help_button):
            b.setFixedWidth(88);bottom.addWidget(b,0,Qt.AlignmentFlag.AlignBottom)
        outer.addLayout(bottom)
        self.pages.currentChanged.connect(self.page_changed)
        self.actions.currentRowChanged.connect(self.row_chosen)
        self.viewport=ViewportPreview(self)
        self._entity_frames={};self._zippo_frames={};self._camera_key=None;self.frames_jobs=[]
        self.timeline_box.setChecked(True)
        self.shared.toggled.connect(self.update_enabled)
        self._undo_state()
        self._apply_page_filter(initial=True)
        self.page_changed(self._shown_page())
        QTimer.singleShot(0,self.show_avatar)

    def _conversation_bindings(self,bindings):
        """Pages for the conversation scripts these pages request
        (Request conversation through handler 0 - A00 only)."""
        read=script.reader(self.exe,self.overlay);pages=[]
        for b in bindings:
            try:pages.append(script.read_graph(read,b.script))
            except ValueError:pass
        area=getattr(self.panel.scene,'area_index',None)
        native=[]
        if self.native_handler==script.AREA_SCRIPT_ACTOR:
            native=list(range(script.CONVERSATION_COUNT.get(area,0)))
        elif self.native_handler and area==0:
            try:native=[r for h,r in script.native_requests(self.exe,self.overlay,self.native_handler) if h==0]
            except (ValueError,IndexError):pass
        found=script.conversations(self.exe,self.overlay,area,pages,native)
        if self.native_handler==script.AREA_SCRIPT_ACTOR:return found
        return [b for b in found if self._conversation_is_near(b,read)]

    NEAR_CONVERSATION=4000

    def _conversation_is_near(self,binding,read):
        """Actors sharing one handler (a town fisherman and the one in his
        house) all request the same conversations; one belongs to the actor
        whose spot its camera looks at. Kept when it names no place."""
        import math
        at=getattr(self.instance,'game_position',None)
        if at is None:return True
        try:nodes=script.read_graph(read,binding.script)
        except ValueError:return True
        spots=[(c.operands[3],c.operands[5]) for c in nodes
               if c.opcode==22 and c.extended and c.operands[2]==0]
        if not spots:return True
        return any(math.hypot(x-at[0],z-at[2])<=self.NEAR_CONVERSATION for x,z in spots)

    def _add_page_tab(self,n,binding):
        if binding.table:
            self.pages.addTab(f'C{binding.request}')
            self.pages.setTabToolTip(n,_tr('Conversation {0}: script 0x{1:08X}, from the conversation table slot 0x{2:08X}. Request conversation (handler 0) runs it.').format(binding.request, binding.script, binding.caller))
        elif getattr(binding,'selector',None) is not None:
            self.pages.addTab(f'{n+1} · {self._selector_name(binding)}')
            self.pages.setTabToolTip(n,self._selector_tip(binding))
        elif getattr(binding,'tests',None):
            self.pages.addTab(f'{n+1}★')
            self.pages.setTabToolTip(n,_tr('A copy that runs only when ')+' and '.join(script.test_text(t) for t in binding.tests)+
                                     _tr('; otherwise the page it came from runs. Script 0x{0:08X}, chosen by a stub in front of the loader call at 0x{1:08X}.').format(binding.script, binding.caller))
        else:
            self.pages.addTab(str(n+1))
            self.pages.setTabToolTip(n,_tr('Script 0x{0:08X}, loaded at 0x{1:08X}').format(binding.script, binding.caller))

    def _overlay_tag(self):
        try:return Path(self.panel.scene.overlay_path).stem
        except AttributeError:return None

    def _handler_text(self):
        """The handler's address, with its name from the decomp where it has one."""
        from game import decomp_view
        text=f'0x{self.native_handler:08X}'
        try:name=decomp_view.function_name(self._overlay_tag(),self.native_handler)
        except (OSError,ValueError):name=None
        return f'{text}  {name}' if name else text

    def _handler_c(self):
        """The handler's decompiled C (the project's Ghidra export), headed, or '' when it has no entry."""
        from game import decomp_view
        try:
            tag=Path(self.panel.scene.overlay_path).stem
            c=decomp_view.function_text(tag,self.native_handler,None)
        except (OSError,AttributeError):c=None
        return _tr('--- Decompiled C ---\n{0}\n\n--- Plain words and disassembly ---\n').format(c) if c else ''

    def _selector_name(self,binding):
        """Short tab text for a page chosen by an actor byte: what hands Tomba's item over, or its value."""
        field,value=binding.selector
        items=[r for r in self._reactions() if r['actor'][field]==value]
        if items:
            names=script._names['items']
            shown=[names.get(r['item'],str(r['item'])) for r in items]
            return shown[0] if len(shown)==1 else f'{shown[0]} +{len(shown)-1}'
        return _tr('state {0}').format(value)

    def _selector_tip(self,binding):
        field,value=binding.selector
        return (_tr('Runs when this NPC’s byte +0x{0:02X} ({1}) is {2}: the handler loads the script from slot {3} of the table at 0x{4:08X}. Script 0x{5:08X}.').format(field, script.ACTOR_FIELDS.get(field,"state"), value, value, binding.slot-4*value, binding.script))

    def _reactions(self):
        """Per item Tomba can hand over: what the NPC's own item test does with it (run in the emulator)."""
        rows=self.__dict__.get('_reaction_rows')
        if rows is None:
            from game import item_scan
            try:rows=item_scan.item_reactions(self.exe,self.overlay,self.native_handler,self.__dict__.get('_flow')) if self.native_handler else []
            except Exception:rows=[]
            self._reaction_rows=rows
        return rows

    def _selector_lines(self,binding):
        """Words for what picks a selector page: the byte's value and the items whose test sets it."""
        field,value=binding.selector
        out=[_tr('This NPC’s {0} byte (+0x{1:02X}) is {2}  (slot {3} of the script table at 0x{4:08X}).').format(script.ACTOR_FIELDS.get(field,"state"), field, value, value, binding.slot-4*value)]
        gives=0x60
        for r in self._reactions():
            if r['actor'][field]!=value:continue
            back=r['actor'][gives]|r['actor'][gives+1]<<8
            line=_tr('Tomba hands over {0}').format(script.item_label(r["item"]))
            if back and back!=r['item']:line+=_tr('  →  the NPC hands back {0}').format(script.item_label(back))
            elif back:line+=_tr('  →  the NPC hands it back')
            out.append('◆ '+line)
        if len(out)==1:out.append(_tr('Set by the NPC’s own code, not by a handed-over item (it starts at 0, then moves on as the conversation is won).'))
        return out

    def conversation_page(self,request):
        return next((n for n,b in enumerate(self.bindings) if b.table and b.request==request),None)

    def native_music_text(self):
        """The conversation music this NPC's native code starts, if it does."""
        if not self.native_handler:return None
        cached=getattr(self,'_music_text',False)
        if cached is not False:return cached
        try:cues=script.native_music(self.exe,self.overlay,self.native_handler)
        except (ValueError,IndexError):cues=[]
        parts=[]
        for cue in cues:
            sound=script.music_sound(cue)
            slot=script.music_slot(sound) if sound is not None else None
            parts.append(_tr('Track {0}').format(cue)+(_tr('  ·  slot {0}, sound 0x{1:02X}').format(slot, sound) if slot is not None else ''))
        self._music_text=',  '.join(parts) if parts else None
        return self._music_text

    def page_changed(self,index):
        if self.active is not None: self.store_operands()
        self.selected=None
        self.actions.blockSignals(True)
        self.active=index if 0<=index<len(self.bindings) else None
        self.actions.clear()
        self.actions.blockSignals(False)
        binding=self.bindings[self.active] if self.active is not None else None
        for key,value in (('script',binding and f'0x{binding.script:08X}'),
                          ('caller',binding and (_tr('table slot 0x{0:08X}').format(binding.caller) if binding.table else f'0x{binding.caller:08X}')),
                          ('count',None),('handler',self.native_handler and self._handler_text()),('music',self.native_music_text())):
            self.page_fields[key].setText(value or _tr('None'));self.page_fields[key].setCursorPosition(0)
            if key=='music':self.music_player_button.setEnabled(bool(value))     # no cue to hear or change
        self.logic_button.setEnabled(bool(self.bindings))                  # nothing to show without pages
        self.handler_code_button.setEnabled(bool(self.native_handler))
        if self.active is None:
            self.fill_conditions(None)
            if self.native_handler:
                from game.event_preview import native_code_at
                try:self.code_preview.setPlainText((_tr('Native handler - this entity’s behaviour runs here (it has no event pages, so this code is all there is).\n\n') if not self.bindings else '')+self._handler_c()+native_code_at(self.exe,self.overlay,self.native_handler,160,tag=self._overlay_tag()))
                except ValueError as exc:self.code_preview.setPlainText(str(exc))
                self.preview_tabs.setCurrentWidget(self.code_tab)
            else:self.code_preview.setPlainText(_tr('No native handler is associated with this entity.'))
            self.path_preview.set([],None,self.start_position(),self.others(),_tr('No event page'))
            self.status.setText(_tr('No statically resolved native scripts were found for this entity. '
                'Its behaviour is in its handler code (Native code tab); the Model tab shows its model.')
                if not self.bindings else _tr('Every page of this handler is hidden: they belong to other NPCs, or you hid them. '
                'Tick “Show hidden pages” to see them.'))
            sign=self.panel.sign_for_instance(self.instance) if hasattr(self.panel,'sign_for_instance') else None
            self.actions.blockSignals(True);self.actions.clear()
            lines=[]
            body=[]
            try:
                from game import decomp_view
                from game.event_preview import native_c
                tag=Path(self.panel.scene.overlay_path).stem
                text=(decomp_view.function_with_callees(tag,self.native_handler) if self.native_handler else None) or                      (native_c(self.exe,self.overlay,self.native_handler) if self.native_handler else '')
                from game import fun_names
                body=fun_names.rename(text,self.exe,self.overlay).split(chr(10)) if text else []
            except Exception:body=[]
            if not body and not self.native_handler and getattr(self.instance,'pickup',None) is not None:
                # A crystal or apple has no code of its own: the resident placement manager spawns and runs every one from its record.
                from game import decomp_view
                parts=[decomp_view.function_text('MAIN',0,n) for n in ('f_HandlePersistentPickupPlacementManagerActor','f_SpawnPersistentPickupPlacementTable')]
                body=chr(10).join(t for t in parts if t).split(chr(10)) if any(parts) else []
            if body:
                lines+=body
            else:lines.append(_tr('The handler could not be put into C; see Handler code…'))
            if sign is not None:
                lines=[_tr('Signpost: Tomba walks up and presses the action button; sign text {0} is shown:').format(sign[0])]+['    '+part for part in sign[1].split(chr(10))]
            note=self._item_summary()
            if note:lines+=['',note]
            coded=len(body) if sign is None else 0
            in_comment=False
            for n,line in enumerate(lines):
                item=QListWidgetItem(line);item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                if n<coded:
                    item.setData(CODE_ROLE,in_comment);in_comment=c_syntax.spans(line,in_comment)[1]
                self.actions.addItem(item)
            self.actions.blockSignals(False)
            if sign is not None:
                shown=sign[1].replace(chr(10),' / ')
                self.status.setText(_tr('Signpost: Tomba reads it with the action button and sign text {0} shows: “{1}”. The sign bank is System chunk file 2; the slot picks the entry (resident table 0x800A4CA8).').format(sign[0], shown))
                self.code_preview.setPlainText(_tr('Signpost (resident handler 0x80073CD8).')+chr(10)*2+
                    _tr('Shows sign text {0}:').format(sign[0])+chr(10)*2+sign[1])
                self.preview_tabs.setCurrentWidget(self.code_tab)
            self.update_enabled();return
        self.fill_conditions(binding)
        if index not in self.drafts:
            nodes=script.read_graph(script.reader(self.exe,self.overlay),self.bindings[index].script)
            self._separate_all(nodes)
            self.originals[index]=deepcopy(nodes);self.drafts[index]=nodes
        self.populate()

    def _conditions_ready(self,result):
        self._conditions_job=None
        self.__dict__.setdefault('_conditions',{}).update(result)
        EventEditor._CONDITIONS_KEPT[(self.native_handler,hash(self.overlay))]=dict(self._conditions)
        self._apply_page_filter()
        if self.status.text()==_tr('Working out which pages belong to this NPC…'):self.status.setText('')

    def _page_conditions(self,binding):
        """The tests that lead to a page, read once per page."""
        cache=self.__dict__.setdefault('_conditions',{})
        if binding.caller not in cache:
            try:cache[binding.caller]=script.page_conditions(self.exe,self.overlay,self.native_handler,binding.caller,
                                                                flow=self.__dict__.get('_flow'))
            except (ValueError,IndexError,KeyError) as exc:cache[binding.caller]=[_tr('Not read: {0}').format(exc)]
        found=list(cache[binding.caller])
        for tests in getattr(binding,'overridden',()):
            found.insert(0,script.tests_else_text(list(tests)))
        for test in reversed(getattr(binding,'tests',()) or ()):
            found.insert(0,script.test_text(test))
        if getattr(binding,'selector',None) is not None:
            field,value=binding.selector
            found.insert(0,f'NPC {script.ACTOR_FIELDS.get(field,"state")} (+0x{field:02X}) == {value}')
        return found

    def _hide_key(self):
        variant=script.variant_for(self.panel.scene,self.instance)
        return f'eventPages/hidden/{self.native_handler or 0:08X}/{"any" if variant is None else variant}'

    def _user_hidden(self):
        """Pages you hid for this kind of NPC (handler + variant), by script address."""
        import json
        from PyQt6.QtCore import QSettings
        try:return set(json.loads(QSettings('Tomba2Edit','Tomba2Edit').value(self._hide_key(),'[]')))
        except Exception:return set()

    def _save_user_hidden(self,values):
        import json
        from PyQt6.QtCore import QSettings
        QSettings('Tomba2Edit','Tomba2Edit').setValue(self._hide_key(),json.dumps(sorted(values)))

    def page_tab_menu(self,pos):
        n=self.pages.tabAt(pos)
        menu=QMenu(self)
        if n>=0 and n<len(self.bindings) and self.pages.isTabVisible(n):
            hide=menu.addAction(_tr('Hide this page for this NPC'))
            hide.triggered.connect(lambda _=False,i=n:self._hide_page(i))
        if 0<=n<len(self.bindings):
            binding=self.bindings[n]
            if getattr(binding,'tests',None):
                menu.addSeparator()
                change=menu.addAction(_tr('Change this page’s conditions…'))
                change.triggered.connect(lambda _=False,i=n:self._edit_conditions(i))
                gone=menu.addAction(_tr('Remove this conditional page (back to the page it came from)'))
                gone.triggered.connect(lambda _=False,i=n:self._remove_specific(i))
            elif not binding.table and getattr(binding,'selector',None) is None:
                menu.addSeparator()
                make=menu.addAction(_tr('Add a copy of this page that runs only if…'))
                make.triggered.connect(lambda _=False,i=n:self._make_specific(i))
        mine=self._user_hidden()
        restore=menu.addAction(_tr('Show the pages I hid again ({0})').format(len(mine)));restore.setEnabled(bool(mine))
        restore.triggered.connect(self._restore_pages)
        menu.addAction(_tr('Show hidden pages')).setCheckable(True)
        menu.actions()[-1].setChecked(self.show_others.isChecked())
        menu.actions()[-1].triggered.connect(lambda on:self.show_others.setChecked(bool(on)))
        menu.exec(self.pages.mapToGlobal(pos))

    def show_logic(self):
        if not self.bindings:return
        dialog=LogicDialog(self)
        if dialog.exec() and dialog.choice is not None:
            n=dialog.choice
            if not self.pages.isTabVisible(n):self.show_others.setChecked(True)
            self.pages.setCurrentIndex(n)

    def _unsaved_page_edits(self):
        return any(nodes!=self.originals.get(page,nodes) for page,nodes in self.drafts.items())

    def _write_overlay(self,data):
        """Write a changed area file through the Level Editor's project files."""
        path=self.panel.scene.overlay_path
        if Path(path).read_bytes()!=self.overlay:raise ValueError(_tr('The area file changed. Close and reopen Events first.'))
        self.panel._placement_files.update(self.panel._write_placement_files({path:data}))
        self.panel.scene.overlay_data=data
        self.panel._scene_memory_cache.clear()

    def _make_specific(self,n):
        """Add a copy of a page that runs only when conditions hold; the page it
        copies stays as the Else."""
        binding=self.bindings[n]
        variant=script.variant_for(self.panel.scene,self.instance)
        if not self.shared.isChecked():
            QMessageBox.information(self,_tr('Conditional page'),_tr('Tick “Apply shared script binding and dialogue-entry changes” first: '
                                    'this changes the NPC’s native code.'));return
        if self._unsaved_page_edits():
            QMessageBox.information(self,_tr('Conditional page'),_tr('Apply or revert your page edits first.'));return
        dialog=PageConditionDialog(self,variant)
        if not dialog.exec():return
        tests=dialog.tests
        if not tests:
            QMessageBox.information(self,_tr('Conditional page'),_tr('Add at least one condition.'));return
        try:
            nodes=self.drafts.get(n) or script.read_graph(script.reader(self.exe,self.overlay),binding.script)
            data=script.specialise(self.exe,self.overlay,binding,deepcopy(nodes),tests)
            self._write_overlay(data)
        except (ValueError,OSError) as exc:
            QMessageBox.warning(self,_tr('Conditional page'),str(exc));return
        self.reload_pages(data)
        mine=next((i for i,b in enumerate(self.bindings) if b.tests and b.caller==binding.caller
                   and script._same_tests(list(b.tests),tests)),None)
        if mine is not None:
            if not self.pages.isTabVisible(mine):self.show_others.setChecked(True)
            self.pages.setCurrentIndex(mine)
        self.status.setText(_tr('Added a copy that runs when ')+' and '.join(script.test_text(t) for t in tests)+
                            _tr(': tab {0} ★. The page it came from is the Else.').format(mine+1 if mine is not None else "?"))

    def _edit_conditions(self,n=None):
        """Change the conditions of a conditional page made here, in place."""
        n=self.active if n is None else n
        if n is None or not 0<=n<len(self.bindings):return
        binding=self.bindings[n]
        if not getattr(binding,'tests',None):
            QMessageBox.information(self,_tr('Page conditions'),_tr('These conditions are read from the NPC’s own code and are part of it. '
                'Use “Add a copy of this page that runs only if…” to make a page whose conditions you can change.'));return
        if not self.shared.isChecked():
            QMessageBox.information(self,_tr('Page conditions'),_tr('Tick “Apply shared script binding and dialogue-entry changes” first: '
                                    'this changes the NPC’s native code.'));return
        if self._unsaved_page_edits():
            QMessageBox.information(self,_tr('Page conditions'),_tr('Apply or revert your page edits first.'));return
        variant=getattr(self.panel.scene,'event_variants',{}).get(getattr(self.instance,'index',None))
        dialog=PageConditionDialog(self,variant,tests=[dict(t) for t in binding.tests])
        if not dialog.exec():return
        tests=dialog.tests
        if not tests:
            QMessageBox.information(self,_tr('Page conditions'),_tr('A page needs at least one condition. To take the page out, remove it from the tab menu.'));return
        if script._same_tests(list(binding.tests),tests):return
        try:
            nodes=self.drafts.get(n) or script.read_graph(script.reader(self.exe,self.overlay),binding.script)
            data=script.respecialise(self.exe,self.overlay,self.native_handler,binding,deepcopy(nodes),tests)
            self._write_overlay(data)
        except (ValueError,OSError) as exc:
            QMessageBox.warning(self,_tr('Page conditions'),str(exc));return
        self.reload_pages(data)
        mine=next((i for i,b in enumerate(self.bindings) if b.tests and script._same_tests(list(b.tests),tests)),None)
        if mine is not None:
            if not self.pages.isTabVisible(mine):self.show_others.setChecked(True)
            self.pages.setCurrentIndex(mine)
        self.status.setText(_tr('The page now runs when ')+' and '.join(script.test_text(t) for t in tests)+'.')

    def _remove_specific(self,n):
        binding=self.bindings[n]
        if self._unsaved_page_edits():
            QMessageBox.information(self,_tr('NPC-specific page'),_tr('Apply or revert your page edits first.'));return
        if not self.shared.isChecked():
            QMessageBox.information(self,_tr('NPC-specific page'),_tr('Tick “Apply shared script binding and dialogue-entry changes” first.'));return
        if QMessageBox.question(self,_tr('Conditional page'),_tr('Remove this page? The NPC goes back to the page it came from, and the copy is deleted.')
                                )!=QMessageBox.StandardButton.Yes:return
        try:
            data=script.unspecialise(self.exe,self.overlay,binding);self._write_overlay(data)
        except (ValueError,OSError) as exc:
            QMessageBox.warning(self,_tr('NPC-specific page'),str(exc));return
        self.reload_pages(data)
        self.status.setText(_tr('The conditional page is removed.'))

    def _hide_page(self,n):
        """Take a page off this NPC's tabs. Only what the editor shows changes;
        the game still runs the page for whoever its code gives it to."""
        mine=self._user_hidden();mine.add(f'{self.bindings[n].caller:08X}:{self.bindings[n].script:08X}');self._save_user_hidden(mine)
        self._apply_page_filter()
        self.status.setText(_tr('Page hidden for this NPC (right-click a tab → “Show the pages I hid again” to bring it back). '
                            'The game itself is unchanged.'))

    def _restore_pages(self):
        self._save_user_hidden(set());self._apply_page_filter()
        self.status.setText(_tr('The pages you hid are shown again.'))

    def _page_masters(self):
        """{page index: the dialogue masters its Show text rows speak from}."""
        if '_masters' not in self.__dict__ or self.__dict__.get('_masters_for') is not self.bindings:
            read=script.reader(self.exe,self.overlay);found={}
            for n,binding in enumerate(self.bindings):
                try:rows=script.read_graph(read,binding.script)
                except ValueError:rows=[]
                found[n]={c.operands[0]&0xfff for c in rows if c.opcode in (0,1) and c.operands[1]>=0 or c.opcode in (0,1)}
            self._masters=found;self._masters_for=self.bindings
        return self._masters

    def _fill_talk_filter(self,masters):
        """The "Talks from" choices (once per set of pages); the master chosen, or None."""
        wanted=sorted({m for found in masters.values() for m in found})
        have=[self.talk_filter.itemData(i) for i in range(1,self.talk_filter.count())]
        if have!=wanted or self.talk_filter.count()==0:
            keep=self.talk_filter.currentData()
            self.talk_filter.blockSignals(True);self.talk_filter.clear();self.talk_filter.addItem(_tr('any dialogue'),None)
            for m in wanted:
                pages=sum(1 for found in masters.values() if m in found)
                self.talk_filter.addItem(_tr('dialogue {0} ({1} page{2})').format(m, pages, "s" if pages!=1 else ""),m)
            i=self.talk_filter.findData(keep);self.talk_filter.setCurrentIndex(max(i,0));self.talk_filter.blockSignals(False)
        return self.talk_filter.currentData()

    def _apply_page_filter(self,*_args,initial=False):
        """Hide the pages a shared handler keeps for other NPCs (their variant
        test fails for this NPC's scene record), unless asked to show them."""
        variant=getattr(self.panel.scene,'event_variants',{}).get(getattr(self.instance,'index',None))
        hidden=set();self._by_hand=set()
        if variant is not None and self.native_handler and self.bindings:
            # A shared loader call can select different scripts for different NPCs.
            # Match full bindings after constraining native flow to this identity;
            # mutable quest flags and phase counters remain unknown.
            key=(self.native_handler,variant,hash(self.exe),hash(self.overlay))
            identity=lambda b:(b.caller,b.script,b.hi_at,b.lo_at,b.selector)
            if key not in EventEditor._SLOT_KEPT:
                try:
                    own=script.pages_for_variant(self.exe,self.overlay,self.native_handler,variant)
                    EventEditor._SLOT_KEPT[key]=None if own is None else {identity(b) for b in own}
                except Exception:EventEditor._SLOT_KEPT[key]=None
            own=EventEditor._SLOT_KEPT[key]
            if own is not None:
                hidden|={n for n,b in enumerate(self.bindings) if not b.table and identity(b) not in own}
            cache=self.__dict__.setdefault('_conditions',{})
            kept=EventEditor._CONDITIONS_KEPT.get((self.native_handler,hash(self.overlay)))
            if kept:cache.update(kept)
            missing=[b.caller for n,b in enumerate(self.bindings) if not b.table and b.caller not in cache
                     and (n not in hidden or self.show_others.isChecked())]
            if missing and not self.__dict__.get('_conditions_job'):
                job=self._conditions_job=ConditionsDecode(self.exe,self.overlay,self.native_handler,sorted(set(missing)),self)
                job.decoded.connect(self._conditions_ready);job.start()
                self.status.setText(_tr('Working out which pages belong to this NPC…'))
        mine=self._user_hidden()
        for n,binding in enumerate(self.bindings):
            if f'{binding.caller:08X}:{binding.script:08X}' in mine and n not in hidden:hidden.add(n);self._by_hand.add(n)
        self._other_pages=hidden
        show=self.show_others.isChecked()
        masters=self._page_masters()
        chosen=self._fill_talk_filter(masters)
        quiet=set()
        if chosen is not None:
            quiet={n for n,found in masters.items() if found and chosen not in found}
        for n in range(self.pages.count()):self.pages.setTabVisible(n,(show or n not in hidden) and n not in quiet)
        self._renumber_tabs()
        hidden=hidden|quiet
        self.show_others.setEnabled(bool(hidden))
        self.show_others.setText(_tr('Show hidden pages')+(_tr(' ({0} hidden)').format(len(hidden)) if hidden and not show else ''))
        if hidden:
            self.show_others.setToolTip((_tr('This NPC’s scene-record variant is {0}; ').format(variant) if variant is not None else '')+
                _tr('{0} page(s) are hidden: those a shared handler keeps for another variant, and any you hid (right-click a tab). Tick to show them all.').format(len(hidden)))
        if self._shown_page()<0:
            first=next((n for n in range(self.pages.count()) if self.pages.isTabVisible(n)),self.pages.currentIndex())
            self.pages.blockSignals(initial)
            self.pages.setCurrentIndex(first);self.pages.blockSignals(False)
        shown=self._shown_page()                 # the tab bar says nothing when the last tab goes or the first returns
        if not initial and shown!=(-1 if self.active is None else self.active) and self.bindings:self.page_changed(shown)

    def _shown_page(self):
        """The page on show, or -1 with every page hidden: the handler stands in for them, not another NPC's page."""
        n=self.pages.currentIndex()
        return n if self.pages.isTabVisible(n) else -1

    def _renumber_tabs(self):
        """Number the tabs you can see 1, 2, 3 ... : a page keeps its place in the handler's whole list internally, but
        counting in that list showed a tab strip starting at 29 once the other NPCs' pages were hidden."""
        import re
        count=0
        for n in range(self.pages.count()):
            if not self.pages.isTabVisible(n):continue
            text=self.pages.tabText(n)
            match=re.match(r'^\d+(.*)$',text)
            if match:
                count+=1;self.pages.setTabText(n,f'{count}{match.group(1)}')

    def _item_summary(self):
        """One line on the items this NPC's handler checks, gives and takes ('' if none)."""
        if self.__dict__.get('_items_note') is not None:return self._items_note
        text=''
        try:
            from game import item_scan
            tag=Path(self.panel.scene.overlay_path).stem
            found=item_scan.scan_handler(self.exe,self.overlay,self.native_handler,item_scan._symbols(tag)) if self.native_handler else None
            names=script._names.get('items',{})
            label=lambda ids:', '.join(f'{names.get(n,n)}' for n in sorted(ids))
            parts=[f'{word} {label(found[key])}' for key,word in (('used',_tr('Reacts to Tomba using')),('has',_tr('Checks')),('script',_tr('Page rows use')),('gives',_tr('Gives')),('takes',_tr('Takes'))) if found and found[key]]
            if found and found['spawns_used']:parts.append(_tr('takes any item Tomba uses on it'))
            for low,high in sorted(found['used_ranges']) if found else ():parts.append(_tr('reacts to items {0}-{1}').format(low, high))
            if found and found['reads_used'] and not found['used'] and not found['used_ranges'] and not found['spawns_used']:parts.append(_tr('reads which item was used'))
            if found and found['routines']:parts.append(_tr('item routines: ')+', '.join(sorted(found['routines'])))
            text=_tr('Items: ')+' · '.join(parts) if parts else ''
        except Exception:text=''
        self._items_note=text;return text

    def fill_conditions(self,binding):
        self.items_label.setText(self._item_summary());self.items_label.setVisible(bool(self.items_label.text()))
        self.conditions.clear()
        self.edit_conditions_button.setEnabled(bool(binding is not None and getattr(binding,'tests',None)))
        if binding is None:return
        if binding.table:
            for line in (_tr('Conversation {0}: started on Zippo by').format(binding.request),
                         _tr('Request conversation (handler 0) on a page of an NPC in this area.')):
                self.conditions.addItem(line)
            return
        found=self._page_conditions(binding)
        if not found:self.conditions.addItem(_tr('No test on the way to this page: it runs whenever its code is reached.'))
        if getattr(binding,'selector',None) is not None:
            for line in self._selector_lines(binding):self.conditions.addItem(line)
            found=[f for f in found if not f.startswith('NPC ') or '(+0x' not in f]
        for line in found:self.conditions.addItem('◆ '+script.plain_condition(line))

    AVATAR_HEADING = 0.0     # with the facing undone, 0 shows every actor's front

    def show_avatar(self):
        """The entity's model in the Graphic box, turned to face the viewer
        whatever way the game turned it (its baked facing undone)."""
        model=self._entity_model(None,face_front=True)
        if model is None:return
        if not getattr(self,'_avatar_vram',False):
            self.avatar.set_vram(self.panel.viewer.vram_raw_bytes,self.panel.viewer.vram_qimage);self._avatar_vram=True
        self.avatar.model_data=model;self.avatar.hidden_groups=set();self.avatar.prepare_buffers()
        self.avatar.frame_model(heading=self.AVATAR_HEADING);self.avatar.update()

    def start_position(self):
        """Where the entity stands before any preview moved it."""
        base=getattr(getattr(self,'viewport',None),'base_game',None)
        if base is not None:return base
        try:return tuple(float(v) for v in self.instance.game_position)
        except (AttributeError,TypeError):return None

    def others(self):
        scene=getattr(self.panel.scene,'instances',None) or ()
        room=getattr(self.instance,'scene',None)
        out=[]
        for i in scene:
            if i is self.instance or getattr(i,'scene',None)!=room:continue
            try:out.append(tuple(float(v) for v in i.game_position))
            except (AttributeError,TypeError):pass
        return out

    def describe(self,c):
        """The row's summary, with the dialogue line or item name when known."""
        text=script.summary(c)
        if c.opcode in (0,1) and c.operands[1]<0:
            # The row names no entry: the NPC's code stores one into the actor (+0x7A) first. Say which it can store.
            cache=self.__dict__.setdefault('_selectors',{})
            if self.native_handler not in cache:
                try:cache[self.native_handler]=script.native_selectors(self.exe,self.overlay,self.native_handler) if self.native_handler else []
                except Exception:cache[self.native_handler]=[]
            values=sorted({v for v,_a,_c in cache[self.native_handler]})
            if values:text=text.replace(',?  (entry chosen at run time)',','+('/'.join(str(v) for v in values[:8])+('/…' if len(values)>8 else ''))+'  (one of these, picked by the NPC’s code)')
        try:
            if c.opcode in (0,1) and c.operands[1]>=0:
                self.load_bank()
                entries=self.bank['entries'][c.operands[0]&0xfff]['entries']
                line=plain_line(entries[c.operands[1]]['text'])
                if line:text+=f': “{line}”'
            elif c.opcode==13 and c.operands[0]&0xff==0:
                page=self.conversation_page(c.operands[1])
                if page is not None:
                    text+=_tr(' - conversation script, tab C{0}').format(c.operands[1])
                    first=self._first_line(self.bindings[page].script)
                    if first:text+=f': “{first}”'
                else:text+=_tr(' - conversation script not in this area file (set at run time)')
            elif c.opcode==40 and c.operands[0] in (2,3):
                name=self.item_name(c.operands[1])
                if name:text+=f' - {name}'
            elif c.opcode==62:
                text='◆ '+self.script_block(c).title
            elif c.opcode==40 and c.operands[0] in (0,1):
                line=self.system_message(c.operands[1])
                if line:text+=f' - “{line}”'
        except (ValueError,OSError,KeyError,IndexError,TypeError):pass
        return text

    def script_block(self,c):
        """The routine a command runs, as grouped actions (game/native_blocks.py)."""
        cache=self.__dict__.setdefault('_blocks',{})
        key=(script.code_pointer(c),hash(self.overlay))
        if key not in cache:cache[key]=native_blocks.build(self.exe,self.overlay,key[0])
        return cache[key]

    def _first_line(self,address):
        """The first dialogue line a script shows, if it shows one."""
        try:
            for c in script.read_graph(script.reader(self.exe,self.overlay),address):
                if c.opcode in (0,1) and c.operands[1]>=0:
                    self.load_bank()
                    return self.bank['entries'][c.operands[0]&0xfff]['entries'][c.operands[1]]['text'] and plain_line(self.bank['entries'][c.operands[0]&0xfff]['entries'][c.operands[1]]['text'])
        except (ValueError,OSError,KeyError,IndexError,TypeError):pass
        return ''

    def system_message(self,number):
        """Resident System message `number` (command 40), plain, or ''."""
        if getattr(self,'_messages',None) is None:
            try:
                from formats.text import system_messages
                scene=self.panel.scene
                idx=getattr(scene,'idx_path',str(Path(scene.dat_path).with_name('TOMBA2.IDX')))
                self._messages=system_messages.load(scene.dat_path,idx)
            except Exception:self._messages=[]
        if not 0<=number<len(self._messages):return ''
        return plain_line(self._messages[number])

    def item_name(self,item):
        if self.items is None:
            try:
                from formats.sprites.pickup_art import item_names
                self.items=item_names(self.panel.exe_path)
            except Exception:self.items={}
        return self.items.get(item)

    def row_parts(self,nodes):
        """(number, indent, command, jump notes, colour) per row."""
        index={c.address:n for n,c in enumerate(nodes)}
        depth=[0]*len(nodes);incoming={}
        for n,c in enumerate(nodes):
            t=c.branch
            if t in index:
                incoming.setdefault(index[t],[]).append(n)
                for k in range(n+1,index[t]):depth[k]+=1
        out=[]
        # What actually runs: a plain command's jump form always jumps (its callback only ever returns 0 or 1, never the
        # "carry on" 2), so the row below it is reached only by a jump or a test that holds.
        # The page starts at row 1, and so does any other page of this entity whose script begins inside these
        # rows: pages share tails, so what looks unreachable from here may be another page's own start.
        starts={b.script for b in getattr(self,'bindings',())}
        roots=[0] if nodes else []
        roots+=[k for k,c in enumerate(nodes) if c.address in starts and k not in roots]
        reached=set(roots);todo=list(roots)
        while todo:
            c=nodes[todo.pop()]
            for target,pointer in c.edges:
                if pointer is None and c.branch is not None and not script.two_way(c.opcode):continue
                k=index.get(target)
                if k is not None and k not in reached:reached.add(k);todo.append(k)
        for n,c in enumerate(nodes):
            notes=[]
            t=c.branch
            text=self.describe(c)
            if t is not None:
                if c.opcode in script.CONDITION_OPS and t in index and index[t]>n:
                    # The rows below run while the test fails: RPG Maker's
                    # "If <condition>:" with the block indented under it.
                    o=c.operands
                    text='If '+script.condition_text(c.opcode,o[0],o[1],o[2],negate=True)+':'
                    notes.append(_tr('(else skip to {0:02d})').format(index[t]+1))
                elif t in index:notes.append(f'⟶ {index[t]+1:02d}'+(_tr(' if true') if c.opcode in script.CONDITION_OPS else ''))
                elif t<script.BASE:
                    # A tail every conversation shares (kept in MAIN.EXE): say what it does, in full.
                    try:
                        steps=script.read_graph(script.reader(self.exe,self.overlay),t)
                        tail=' → '.join(script.summary(x).split(' (')[0] for x in steps[:8])+(' → …' if len(steps)>8 else '')
                    except (ValueError,IndexError):tail=''
                    notes.append(_tr('⟶ GOTO shared resident script 0x{0:08X}').format(t)+(f' [{tail}]' if tail else ''))
            if n not in reached:notes.insert(0,_tr('▫ unused: no page of this entity starts here or jumps here'))
            if c.header&script.END:notes.append('■ end')
            if n in incoming:
                ifs=[k for k in incoming[n] if nodes[k].opcode in script.CONDITION_OPS and k<n]
                if ifs:notes.append(_tr('◁ End of If ')+', '.join(f'{k+1:02d}' for k in ifs))
                other=[k for k in incoming[n] if k not in ifs]
                if other:notes.append('◁ '+', '.join(f'{k+1:02d}' for k in other))
            out.append((n+1,' :  '*depth[n],text,'   '.join(notes),'#7a7a7a' if n not in reached else row_colour(c.opcode)))
        return out

    def row_texts(self,nodes):
        return [f'{n:02d} {indent}@>{text}'+(f'   {notes}' if notes else '')
                for n,indent,text,notes,_ in self.row_parts(nodes)]

    def _fill_row(self,item,parts):
        n,indent,text,notes,_=parts
        item.setText(f'{n:02d} {indent}@>{text}'+(f'   {notes}' if notes else ''))
        item.setData(ROW_ROLE,parts)
        nodes=self.drafts.get(self.active,())
        c=nodes[n-1] if 0<n<=len(nodes) else None
        block=self.script_block(c).rows if c is not None and c.opcode==62 and self.expand_blocks.isChecked() else None
        item.setData(script_blocks.BLOCK_ROLE,block)
        item.setData(GROUP_ROLE,script.presentation_runs(nodes).get(n-1))

    def populate(self,selected=0):
        self.actions.blockSignals(True);self.actions.clear()
        nodes=self.drafts.get(self.active,())
        for c,parts in zip(nodes,self.row_parts(nodes)):
            item=QListWidgetItem();self._fill_row(item,parts)
            if c.opcode not in script.LABELS:item.setToolTip(_tr('Undecoded native action - its code is in the Native code tab.'))
            self.actions.addItem(item)
        self.actions.blockSignals(False)
        self.page_fields['count'].setText(str(len(nodes)))
        selected=max(0,min(selected,len(nodes)-1))
        self.actions.setCurrentRow(selected)
        self.select_action(selected)
        self.update_enabled()

    def store_operands(self):
        if getattr(self,'selected',None) is not None and self.active in self.drafts:
            nodes=self.drafts[self.active]
            if self.selected<len(nodes) and self.fields:
                values=[box.value() for box in self.fields]
                if values!=nodes[self.selected].operands:
                    self.remember()
                    nodes[self.selected].set_operands(values)
                    for n,parts in enumerate(self.row_parts(nodes)):
                        item=self.actions.item(n)
                        if item is not None:self._fill_row(item,parts)

    # --- plain-language controls over the raw operands ---

    FRIENDLY_WHO={30:(1,1),1:(0x8000,2),57:(0x8000,1),58:(0x8000,1)}   # op: (Zippo bit, animation operand)

    def _friendly_fields(self,c):
        """Who plays it and which animation, as a choice and a list, over the
        flag and animation operands (which stay in step and stay editable
        under "Edit raw parameters")."""
        self._anim_combo=None
        if c.opcode in script.MOVE_TURN_OPS and (c.opcode!=58 or script.move_turn_key(c)):
            key=script.move_turn_key(c)
            button=QPushButton((f'{key[0]}: {key[1]}' if key else _tr('Move / Turn'))+_tr('   - change who / what…'))
            button.clicked.connect(self.change_move_turn)
            self.form.insertRow(0,_tr('Move / Turn'),button)
        if not self.raw.isChecked():
            if c.opcode in (18,19) and len(self.fields)>=2:self._event_picker(c)
            elif c.opcode in (60,61,38) and len(self.fields)>=3:self._item_picker(c)
        if c.opcode in TOMBA_OPS and not self.raw.isChecked() and len(self.fields)>(1 if c.opcode==55 else 2):
            tomba_box=self.fields[1 if c.opcode==55 else 2]
            tomba_button=QPushButton(_tr('Browse Tomba’s animations, playing…'))
            tomba_button.clicked.connect(lambda:self.browse_animations('tomba',tomba_box,_tr('Pick a Tomba animation')))
            self.form.insertRow(0,_tr('Tomba animation'),tomba_button)
        if c.opcode not in self.FRIENDLY_WHO or len(self.fields)<3 or self.raw.isChecked():return
        zbit,which=self.FRIENDLY_WHO[c.opcode];flags=self.fields[0];anim=self.fields[which]
        def signed(v):return v-65536 if v>=32768 else v
        who=QComboBox();who.addItems([_tr('This actor'),_tr('Zippo')])
        who.setCurrentIndex(1 if flags.value()&zbit else 0)
        def set_who(i):
            v=(flags.value()&0xffff&~zbit)|(zbit if i else 0);flags.setValue(signed(v))
            self._fill_animations(i==1)
        who.currentIndexChanged.connect(set_who)
        self.form.insertRow(0,_tr('Plays on'),who)
        row=1
        if c.opcode==30:
            wait=QCheckBox(_tr('Wait until it has finished'))
            wait.setChecked(bool(flags.value()&2))
            wait.toggled.connect(lambda on:flags.setValue(signed((flags.value()&0xffff&~2)|(2 if on else 0))))
            self.form.insertRow(row,'',wait);row+=1
        combo=QComboBox();combo.setMaxVisibleItems(24);combo.setMinimumWidth(260)
        self._anim_combo=(combo,anim,who)
        self.form.insertRow(row,_tr('Animation'),combo)
        browse=QPushButton(_tr('Browse animations, playing…'))
        browse.clicked.connect(lambda:self.browse_animations('zippo' if who.currentIndex()==1 else 'self',anim,_tr('Pick an animation')))
        self.form.insertRow(row+1,'',browse)
        def chosen(i):
            value=combo.itemData(i)
            if value is not None and anim.value()!=value:anim.setValue(value)
        combo.activated.connect(chosen)
        anim.valueChanged.connect(lambda _:self._sync_animation_combo())
        for box in (flags,):                       # the raw flag operand is now shown by the choices above
            self.form.setRowVisible(box,False)
        self._fill_animations(who.currentIndex()==1)

    def show_handler_code(self):
        """A window with this NPC's handler as Ghidra's C, as matching C and as disassembly."""
        handler=self.native_handler
        if not handler:
            QMessageBox.information(self,_tr('Handler code'),_tr('No native handler is associated with this entity.'));return
        from game import decomp_view,matching_sources
        from game.event_preview import native_code_at
        tag=Path(self.panel.scene.overlay_path).stem
        try:
            import json
            names=json.loads((Path(__file__).resolve().parents[2]/'decomp'/'symbols_us.json').read_text(encoding='utf-8'))
            name=next((k for k,v in names.items() if isinstance(v,list) and v[0]==tag and v[1]==handler),None)
        except (OSError,ValueError):name=None
        c=decomp_view.function_text(tag,handler,name)
        name=name or decomp_view.function_name(tag,handler)
        from game import fun_names
        c=fun_names.rename(c,self.exe,self.overlay) if c else c
        matching=matching_sources.handler_text(tag,handler)
        try:asm=native_code_at(self.exe,self.overlay,handler,400,with_c=False)
        except ValueError as exc:asm=str(exc)
        dialog=QDialog(self);dialog.setWindowTitle(_tr('Handler code - {0} (0x{1:08X}, {2})').format(name or hex(handler), handler, tag));dialog.resize(1000,720)
        layout=QVBoxLayout(dialog);tabs=QTabWidget();layout.addWidget(tabs)
        mono=QFont('Consolas',9)
        for title,text in (('Decompiled C',c or _tr('The project’s decompiler export has no entry for this routine. The disassembly tab has its code.')),
                           ('Matching C',matching or _tr('2Tombi2Decomp has no matching C for this routine yet.')),(_tr('Disassembly'),asm)):
            box=QPlainTextEdit();box.setReadOnly(True);box.setFont(mono);box.setPlainText(text);box.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap);tabs.addTab(box,title)
            if (title=='Decompiled C' and c) or (title=='Matching C' and matching):c_syntax.CHighlighter(box)
        note=QLabel(self._item_summary() or '');note.setWordWrap(True);layout.addWidget(note)
        close=QPushButton(_tr('Close'));close.clicked.connect(dialog.accept);layout.addWidget(close)
        dialog.exec()

    def browse_animations(self,who,box,title):
        """The animation picker over operand `box`: `who` is 'self' (the entity),
        'zippo' or 'tomba'."""
        from gui.level.animation_picker import AnimationPicker
        dialog=AnimationPicker(self,who,box.value(),title)
        if dialog.exec() and dialog.choice is not None and box.value()!=dialog.choice:box.setValue(dialog.choice)

    def change_move_turn(self):
        """Change who a move / turn row acts on, or what it does, in place."""
        if self.selected is None:return
        row=self.selected;c=self.drafts[self.active][row]
        dialog=MoveTurnDialog(self,c)
        if not dialog.exec() or dialog.choice is None:return
        opcode,values=dialog.choice
        self.store_operands();self.remember()
        old=c.operands
        # The same kind of turn keeps its numbers; only who / how changes.
        if opcode==c.opcode and opcode in (31,52,58,59):
            same_angle=(old[0]&0x7fff)==0 and (values[0]&0x7fff)==0      # an angle stays an angle
            if opcode==31:values=(values[0],old[1],old[2] if same_angle else 0)
            elif opcode==52:values=(values[0],old[1] if (old[0]&0xF)==0 and (values[0]&0xF)==0 else 0,values[2] if len(values)>2 else 0)
            else:values=(values[0],)+tuple(old[1:3])
        try:script.retype(self.drafts[self.active],row,opcode,values)
        except ValueError as exc:self.status.setText(str(exc));return
        self.selected=None;self.populate(row)
        self.command_dialog.title.setText(f'{row+1:02d}  {self.describe(self.drafts[self.active][row])}')

    def _event_picker(self,c):
        """Start / Complete quest event: the game's event list to choose from."""
        names=script._names.get('events',{})
        box=self.fields[0]
        combo=QComboBox();combo.setEditable(True);combo.setMaxVisibleItems(24);combo.setMinimumWidth(320)
        combo.addItem(_tr('(none - only wait for the quest display)'),-1)
        for n in sorted(names):combo.addItem(f'{n} - {names[n]}',n)
        def show():
            i=combo.findData(box.value())
            combo.blockSignals(True)
            if i>=0:combo.setCurrentIndex(i)
            else:combo.setEditText(str(box.value()))
            combo.blockSignals(False)
        def chosen(i):
            if combo.itemData(i) is not None and box.value()!=combo.itemData(i):box.setValue(combo.itemData(i))
        combo.activated.connect(chosen);box.valueChanged.connect(lambda _:show());show()
        self.form.insertRow(0,_tr('Quest event'),combo)
        wait=QCheckBox(_tr('Carry on while its banner shows (do not wait for it)'))
        wait.setChecked(bool(self.fields[1].value()))
        wait.toggled.connect(lambda on:self.fields[1].setValue(1 if on else 0))
        self.form.insertRow(1,'',wait)
        for field in (box,self.fields[1]):self.form.setRowVisible(field,False)

    def _item_picker(self,c):
        """Item / pickup rows: the game's item list, and what the flag bits mean, as choices."""
        box=self.fields[0]
        mask=0xfff if c.opcode==38 else 0x3ff
        names=script._names.get('items',{})
        def signed(v):return v-65536 if v>=32768 else v
        def word():return box.value()&0xffff
        combo=QComboBox();combo.setEditable(True);combo.setMaxVisibleItems(24);combo.setMinimumWidth(320)
        for n in sorted(names):combo.addItem(f'{n} - {names[n]}',n)
        kinds=[(0x1000,_tr('It is a weapon (the weapon table, not the item list)')),(0x2000,_tr('It is a linked reward (the id below is a reward number, not an item)'))]
        if c.opcode==38:kinds=kinds[:1]
        checks=[]
        def refresh():
            value=word();reward=bool(value&0x2000)
            combo.setEnabled(not reward and not value&0x1000)
            i=combo.findData(value&mask);combo.blockSignals(True)
            if i>=0:combo.setCurrentIndex(i)
            else:combo.setEditText(str(value&mask))
            combo.blockSignals(False)
        def set_low(i):
            data=combo.itemData(i)
            if data is not None:box.setValue(signed((word()&~mask)|data))
        combo.activated.connect(set_low)
        self.form.insertRow(0,_tr('Item') if c.opcode!=38 else _tr('Pickup item'),combo)
        row=1
        def flag_box(bit,text):
            check=QCheckBox(text);check.setChecked(bool(word()&bit))
            check.toggled.connect(lambda on,b=bit:(box.setValue(signed((word()&~b)|(b if on else 0))),refresh()))
            return check
        for bit,text in kinds:
            self.form.insertRow(row,'',flag_box(bit,text));row+=1
        if c.opcode==60:
            self.form.insertRow(row,'',flag_box(0x800,_tr('Keep it: it is not taken from his bag and no message shows')));row+=1
            self.form.insertRow(row,'',flag_box(0x4000,_tr('Hand-off form (the item moves on to another effect)')));row+=1
        if c.opcode==61:
            self.form.insertRow(row,'',flag_box(0x800,_tr('The sequence ends as soon as it is handed over')));row+=1
        box.valueChanged.connect(lambda _:refresh());refresh()

    def _sync_animation_combo(self):
        pack=getattr(self,'_anim_combo',None)
        if not pack:return
        combo,anim,_who=pack
        try:
            i=combo.findData(anim.value())
            combo.blockSignals(True)
            if i>=0:combo.setCurrentIndex(i)
            else:combo.setEditText(str(anim.value())) if combo.isEditable() else None
            combo.blockSignals(False)
        except RuntimeError:self._anim_combo=None

    def _fill_animations(self,zippo):
        pack=getattr(self,'_anim_combo',None)
        if not pack:return
        combo,anim,_who=pack
        key='zippo' if zippo else 'self'
        cache=getattr(self,'_catalogues',None)
        if cache is None:cache=self._catalogues={}
        if key in cache:
            try:
                combo.blockSignals(True);combo.clear()
                if not cache[key]:combo.addItem(_tr('(animations unavailable here)'),None)
                for n,ticks,loops in cache[key]:
                    combo.addItem(_tr('{0} - {1} ticks').format(n, ticks)+(_tr(', loops') if loops else ''),n)
                if anim.value()<0:combo.insertItem(0,_tr('−1 - back to rest'),-1)
                combo.blockSignals(False);self._sync_animation_combo()
            except RuntimeError:self._anim_combo=None
            return
        combo.clear();combo.addItem(_tr('Loading animations…'),None)
        job=CatalogueDecode(self.panel.scene,self.instance,self.bindings[self.active].animations if self.active is not None else None,key,self)
        self.frames_jobs.append(job);job.decoded.connect(self._catalogue_ready);job.start()

    def _catalogue_ready(self,result):
        job=self.sender()
        if job in self.frames_jobs:self.frames_jobs.remove(job)
        who,items,error=result
        if not hasattr(self,'_catalogues'):self._catalogues={}
        self._catalogues[who]=items
        pack=getattr(self,'_anim_combo',None)
        if pack:self._fill_animations(pack[2].currentIndex()==1)

    def select_action(self,row):
        self.animation_timer.stop()
        self.preview_generation+=1
        self.preview_model_button.setEnabled(True)
        self.store_operands()
        self.selected=None
        while self.form.rowCount(): self.form.removeRow(0)
        self.fields=[]
        nodes=self.drafts.get(self.active,())
        if not 0<=row<len(nodes):return
        self.selected=row;c=nodes[row]
        self.sound_button.setEnabled(c.opcode==46)
        self.show_code(c)
        self.preview_model_button.setText(_tr('Play on entity model') if c.opcode in ANIMATION_OPS else _tr('Show selected entity model'))
        self.tomba_button.setEnabled(c.opcode in TOMBA_OPS)
        tab=(0 if c.opcode in TEXT_TAB_OPS or c.opcode in MODEL_TAB_OPS or c.opcode==62 else
             1 if c.opcode in PATH_TAB_OPS else 2)
        self.preview_tabs.setCurrentIndex(tab)
        labels=script.FIELDS.get(c.opcode,())
        editable=(c.opcode in script.FIELDS and c.opcode!=62) or self.raw.isChecked()
        for n,value in enumerate(c.operands):
            box=DragSpinBox();box.setRange(-32768,32767);box.setValue(value)
            box.setEnabled(editable)
            self.fields.append(box)
            box.valueChanged.connect(lambda _:self._field_timer.start())
            name=_tr(labels[n]) if n<len(labels) else (_tr('Parameter {0}').format(n+1) if n<3 else _tr('Extended parameter {0}').format(n-2))
            self.form.addRow(name,box)
        self._friendly_fields(c)
        index={x.address:n for n,x in enumerate(nodes)}
        if c.branch in index and script.writable():
            jump=QSpinBox();jump.setRange(1,len(nodes));jump.setValue(index[c.branch]+1)
            jump.setToolTip(_tr('The row this command jumps to (for an If: where its block ends).'))
            def retarget(box=jump,command=c):
                n=box.value()-1;rows=self.drafts[self.active]
                if rows[n].address==command.branch:return
                self.store_operands();self.remember();script.set_branch_target(command,rows[n].address)
                keep=self.selected;self.selected=None;self.populate(keep)
            jump.editingFinished.connect(retarget)
            self.form.addRow(_tr('Jump to row'),jump)
        targets=', '.join((_tr('Next') if p is None else _tr('Jump'))+f': 0x{a:X}' for a,p in c.edges)
        extra=_tr(' Branch form: this action always takes its jump.') if c.dead_tail else ''
        self.flow.setText(_tr('{0} - native command 0x{1:02X}, flags 0x{2:04X}. ').format(c.label, c.opcode, c.header&0xf800)+(targets or _tr('Ends this script.'))+extra)
        self.show_text(c)
        self.update_path(row)
        if c.opcode==47:self.play_voice.setEnabled(True)
        if c.opcode in (0,1):
            self.status.setText(_tr('Dialogue resolved from the native presentation. A negative entry is chosen by NPC code at runtime; browsing candidates does not change that.'))
        elif c.opcode in (13,14,47):
            self.status.setText(_tr('Voice and conversation parameters are native selectors; resident voice IDs play from their XA descriptors.'))
        elif c.opcode in self.PROGRESS_OPS:
            self.status.setText(self.progress_note(c))
        elif c.opcode==62:
            self.status.setText(_tr('Script block: the actions the game’s routine performs. Play simulates it; hover a row for the exact '
                'test or routine. It is read-only here (the Native code tab edits its numbers).'))
        elif c.opcode in PATH_TAB_OPS:
            self.status.setText(_tr('Scene path follows the rows as listed (branches are not chosen). Positions are game units; 30 ticks ≈ 1 s.'))
        elif c.opcode not in script.FIELDS:
            self.status.setText(_tr('Undecoded parameters are read-only unless “Edit raw parameters” is ticked.'))
        else:self.status.setText(_tr('Wait timers use game ticks. Animation IDs and movement parameters belong to this actor’s native resources.'))
        self.update_enabled()

    # --- editing native code in place ---

    CODE_LINE=r'^\s*(?:0x)?([0-9A-Fa-f]{8})\s+([0-9A-Fa-f]{8})\s+(.+?)\s*$'

    def _code_lines(self,text):
        import re
        out={}
        for line in text.splitlines():
            m=re.match(self.CODE_LINE,line)
            if m:out[int(m.group(1),16)]=(int(m.group(2),16),' '.join(m.group(3).split()))
        return out

    # An instruction's one editable number: an immediate, offset, shift or
    # target - never part of the mnemonic or a register name (a0, s1, t9...).
    CODE_NUMBER=r'(?<![A-Za-z0-9_$.])(-?(?:0x[0-9A-Fa-f]+|\d+))(?![A-Za-z0-9_])'

    def _code_template(self,text):
        """(text with its number as {}, the number) or (None, '')."""
        import re
        mnemonic=text.split(' ',1)[0]
        if mnemonic.startswith('.'):return None,''      # raw data words stay as they are
        m=re.search(self.CODE_NUMBER,text[len(mnemonic):])
        if not m:return None,''
        at=len(mnemonic)+m.start(1);end=len(mnemonic)+m.end(1)
        return text[:at]+'{}'+text[end:],m.group(1)

    def edit_code(self,on):
        from PyQt6.QtWidgets import QTableWidgetItem
        if on:
            lines=self._code_lines(self.code_preview.toPlainText())
            if not lines:
                self.code_edit.setChecked(False);self.status.setText(_tr('There are no instructions here to edit.'));return
            self._code_rows=[];self._code_done=[];self._code_undone=[];self._code_last={}
            self._code_replaying=True
            table=self.code_table;table.setRowCount(len(lines))
            for row,(address,(word,text)) in enumerate(sorted(lines.items())):
                template,value=self._code_template(text)
                self._code_rows.append((address,word,text,template,value))
                cells=(QTableWidgetItem(f'{address:08X}'),QTableWidgetItem(text if template is None else template.replace('{}','#')),
                       QTableWidgetItem(value))
                for column,item in enumerate(cells):
                    flags=Qt.ItemFlag.ItemIsSelectable|Qt.ItemFlag.ItemIsEnabled
                    if column==2 and template is not None:flags|=Qt.ItemFlag.ItemIsEditable
                    item.setFlags(flags);table.setItem(row,column,item)
            table.resizeColumnToContents(0);table.resizeColumnToContents(2)
            self._code_replaying=False
            self.code_preview.hide();table.show()
            self.code_save.setEnabled(True);self.code_discard.setEnabled(True);self._code_buttons()
            self.status.setText(_tr('Editing native code: only the numbers can change (immediates, offsets, shifts, targets). '
                                'Instructions keep their place; Save assembles and writes them.'))
        else:
            self.code_table.hide();self.code_preview.show()
            self._code_rows=[];self._code_done=[];self._code_undone=[]
            for b in (self.code_save,self.code_undo,self.code_redo,self.code_discard):b.setEnabled(False)

    def _code_cell_changed(self,item):
        if self._code_replaying or item.column()!=2:return
        row=item.row();before=self._code_last.get(row,self._code_rows[row][4])
        self._code_done.append((row,before,item.text()));self._code_undone.clear()
        self._code_last[row]=item.text();self._code_buttons()

    def _code_set(self,row,text):
        item=self.code_table.item(row,2)
        self._code_replaying=True;item.setText(text);self._code_last[row]=text;self._code_replaying=False

    def code_undo_step(self):
        if not self._code_done:return
        row,before,after=self._code_done.pop();self._code_set(row,before)
        self._code_undone.append((row,before,after));self._code_buttons()

    def code_redo_step(self):
        if not self._code_undone:return
        row,before,after=self._code_undone.pop();self._code_set(row,after)
        self._code_done.append((row,before,after));self._code_buttons()

    def _code_buttons(self):
        editing=self.code_edit.isChecked()
        self.code_undo.setEnabled(editing and bool(self._code_done))
        self.code_redo.setEnabled(editing and bool(self._code_undone))

    def code_changes(self):
        """{address: new word} from the changed numbers, or raise ValueError."""
        from psx.mips import assemble,AssemblyError
        changes={}
        for row,(address,word,text,template,value) in enumerate(self._code_rows):
            item=self.code_table.item(row,2)
            if template is None or item is None or item.text().strip()==value:continue
            try:new=assemble(template.format(item.text().strip()),address)
            except (AssemblyError,ValueError,IndexError) as exc:
                raise ValueError(f'0x{address:08X} {template.replace("{}","#")}: {exc}') from None
            if new!=word:changes[address]=new
        return changes

    def save_code(self):
        import struct
        try:changes=self.code_changes()
        except ValueError as exc:
            QMessageBox.warning(self,_tr('Code not saved'),str(exc));return
        if not changes:
            self.status.setText(_tr('No instruction changed.'));self.code_edit.setChecked(False);return
        resident=[a for a in changes if a<script.BASE]
        from psx.mips import Instruction
        listing='\n'.join(f'0x{a:08X}: {Instruction(a,w).text()}' for a,w in sorted(changes.items())[:12])
        warn=_tr('\n\nMAIN.EXE is shared by every area.') if resident else ''
        if QMessageBox.question(self,_tr('Save native code'),_tr('Write {0} instruction(s)?\n\n{1}{2}').format(len(changes), listing, warn))!=QMessageBox.StandardButton.Yes:
            return
        if not self._apply_code(changes):return
        self.code_edit.setChecked(False)
        c=self.drafts[self.active][self.selected] if self.active is not None and self.selected is not None else None
        if c is not None:self.show_code(c)
        self.status.setText(_tr('Wrote {0} instruction(s).').format(len(changes)))

    def _apply_code(self,changes):
        """Write changed instruction words ({address: word}) into the area file
        or MAIN.EXE through the Level Editor's project files. True on success."""
        import struct
        panel=self.panel;files={}
        main=struct.unpack_from('<I',self.exe,24)[0]
        overlay=bytearray(self.overlay);exe=bytearray(self.exe)
        for address,word in changes.items():
            if address>=script.BASE:
                at=address-script.BASE
                if at+4>len(overlay):QMessageBox.warning(self,_tr('Code not saved'),_tr('0x{0:08X} is past the area file.').format(address));return False
                struct.pack_into('<I',overlay,at,word)
            else:
                at=address-main+0x800
                if not 0x800<=at<=len(exe)-4:QMessageBox.warning(self,_tr('Code not saved'),_tr('0x{0:08X} is outside MAIN.EXE.').format(address));return False
                struct.pack_into('<I',exe,at,word)
        try:
            if bytes(overlay)!=self.overlay:
                path=panel.scene.overlay_path
                if Path(path).read_bytes()!=self.overlay:raise ValueError(_tr('The area file changed. Reopen Events before saving code.'))
                files[path]=bytes(overlay)
            if bytes(exe)!=self.exe:
                if Path(panel.exe_path).read_bytes()!=self.exe:raise ValueError(_tr('MAIN.EXE changed. Reopen Events before saving code.'))
                files[panel.exe_path]=bytes(exe)
            panel._placement_files.update(panel._write_placement_files(files))
        except (ValueError,OSError) as exc:
            QMessageBox.warning(self,_tr('Code not saved'),str(exc));return False
        if bytes(overlay)!=self.overlay:panel.scene.overlay_data=bytes(overlay)
        self.overlay,self.exe=bytes(overlay),bytes(exe)
        panel._scene_memory_cache.clear()
        return True

    def open_music_player(self):
        """A little player over the conversation cues the game has (1-8): each one's sound and SEQ slot, which ones this
        area can actually play, and the cue this NPC starts marked. Play renders the SEQ the way the game would."""
        from PyQt6.QtWidgets import QListWidget,QListWidgetItem
        try:sites=script.native_music_sites(self.exe,self.overlay,self.native_handler) if self.native_handler else []
        except Exception:sites=[]
        default=sites[0][1] if sites else None
        try:
            from formats.audio import seq
            have=dict((k,v) for k,v in seq.overlay(Path(self.panel.scene.overlay_path).stem,self.overlay) if k is not None)
        except Exception:have={}
        dialog=getattr(self,'_music_dialog',None)
        if dialog is not None:dialog.close()
        dialog=self._music_dialog=QDialog(self);dialog.setWindowTitle(_tr('Conversation music'));dialog.resize(380,300)
        layout=QVBoxLayout(dialog)
        note=QLabel(_tr('This NPC starts ')+(_tr('cue {0}.').format(default) if default else _tr('no fixed cue (its page can start one with “Start conversation music”).'))+
                    _tr('  Cues that open an empty SEQ slot play nothing in this area.'));note.setWordWrap(True);layout.addWidget(note)
        listing=QListWidget();layout.addWidget(listing,1)
        for cue in range(1,9):
            sound=script.music_sound(cue);slot=script.music_slot(sound) if sound is not None else None
            playable=slot is not None and (slot<10 or slot in have)
            text=_tr('Cue {0}   sound 0x{1:02X}  SEQ slot {2}').format(cue, sound, slot)+('   ★' if cue==default else '')+('' if playable else _tr('   (empty here)'))
            item=QListWidgetItem(text);item.setData(Qt.ItemDataRole.UserRole,cue)
            if not playable:item.setFlags(item.flags()&~Qt.ItemFlag.ItemIsEnabled)
            if cue==default:
                f=item.font();f.setBold(True);item.setFont(f)
            listing.addItem(item)
        if default:listing.setCurrentRow(default-1)
        status=QLabel('');layout.addWidget(status)
        row=QHBoxLayout();play=QPushButton(_tr('Play'));stop=QPushButton(_tr('Stop'));close=QPushButton(_tr('Close'))
        for b in (play,stop,close):row.addWidget(b)
        layout.addLayout(row)
        use=QHBoxLayout();this=QPushButton(_tr('Use for this NPC…'));every=QPushButton(_tr('Use for every NPC here…'))
        this.setToolTip(_tr('Make the selected cue the one this NPC’s code starts. NPCs sharing its handler change with it.'))
        every.setToolTip(_tr('Make the selected cue the one every NPC in this area starts when it talks.'))
        use.addWidget(this);use.addWidget(every);layout.addLayout(use)
        def chosen():
            item=listing.currentItem()
            return None if item is None else item.data(Qt.ItemDataRole.UserRole)
        this.clicked.connect(lambda:self._apply_cue(chosen(),False,dialog))
        every.clicked.connect(lambda:self._apply_cue(chosen(),True,dialog))
        cache=self.__dict__.setdefault('_cue_wavs',{})
        def start():
            item=listing.currentItem()
            if item is None:return
            cue=item.data(Qt.ItemDataRole.UserRole)
            if cue in cache:self._play_wav(cache[cue]);status.setText(_tr('Playing cue {0}.').format(cue));return
            try:snd=self._snd()
            except Exception as exc:status.setText(str(exc));return
            status.setText(_tr('Rendering cue {0}…').format(cue));play.setEnabled(False)
            job=MusicDecode(snd,Path(self.panel.scene.overlay_path).stem,self.overlay,cue,self);job.key=cue
            def done(result,job=job):
                play.setEnabled(True);wav,why=result
                status.setText(why)
                if wav is not None:
                    cache[job.key]=wav
                    if listing.currentItem() is not None and listing.currentItem().data(Qt.ItemDataRole.UserRole)==job.key:self._play_wav(wav)
            self._cue_job=job;job.decoded.connect(done);job.start()
        play.clicked.connect(start);listing.itemDoubleClicked.connect(lambda _:start())
        stop.clicked.connect(lambda:(self.player.stop(),status.setText(_tr('Stopped.'))))
        close.clicked.connect(dialog.close);dialog.finished.connect(lambda _:self.player.stop())
        dialog.show()

    def _apply_cue(self,cue,everyone,dialog):
        """Rewrite the cue number the NPC code passes to f_BeginScriptedInteractionAudio: this handler's, or every handler in the area."""
        if cue is None:return
        handlers=[self.native_handler] if self.native_handler else []
        if everyone:
            from game import item_scan
            tag=Path(self.panel.scene.overlay_path).stem
            try:handlers=list(item_scan.handlers_of(tag,self.panel.scene.overlay_path,item_scan._symbols(tag)))
            except Exception:pass
        changes={};touched=0
        for handler in handlers:
            try:sites=script.native_music_sites(self.exe,self.overlay,handler)
            except Exception:continue
            if any(old!=cue for _a,old in sites):touched+=1
            for address,_old in sites:changes[address]=0x24050000|cue       # addiu a1, zero, cue
        if not changes:
            QMessageBox.information(dialog,_tr('Conversation music'),_tr('No NPC code here starts music with a fixed cue that can be changed. '
                'Insert “Start conversation music” in a page instead.'));return
        who=_tr('every NPC in this area ({0} handler(s))').format(touched) if everyone else _tr('this NPC and the others using handler 0x{0:08X}').format(self.native_handler)
        if QMessageBox.question(dialog,_tr('Conversation music'),_tr('Make cue {0} the conversation music for {1}? ({2} instruction(s) in the area file.)').format(cue, who, len(changes)))!=QMessageBox.StandardButton.Yes:return
        if not self._apply_code(changes):return
        self._music_text=False
        self.page_fields['music'].setText(self.native_music_text() or _tr('None'))
        self.music_player_button.setEnabled(bool(self.native_music_text()))
        self.status.setText(_tr('Conversation music cue is now {0} for {1}.').format(cue, who))
        dialog.close()

    def _play_wav(self,wav):
        self.audio.setVolume(1.);self.player.setLoops(1)
        self.voice_buffer=QBuffer(self);self.voice_buffer.setData(QByteArray(wav))
        self.voice_buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.player.setSourceDevice(self.voice_buffer);self.player.play()

    def change_music(self):
        """Pick another conversation-music cue for this NPC: rewrites the cue
        number its native code passes to f_BeginScriptedInteractionAudio."""
        from PyQt6.QtWidgets import QInputDialog
        try:sites=script.native_music_sites(self.exe,self.overlay,self.native_handler) if self.native_handler else []
        except Exception:sites=[]
        if not sites:
            QMessageBox.information(self,_tr('Conversation music'),_tr('This NPC’s code starts no music with a fixed cue that can be changed here. '
                'To add music, insert “Start conversation music” in the Sound tab; it plays from that row on.'));return
        current=sites[0][1]
        names=[]
        for cue in range(1,9):
            sound=script.music_sound(cue);slot=script.music_slot(sound) if sound is not None else None
            names.append(_tr('{0}  (sound 0x{1:02X}, SEQ slot {2})').format(cue, sound, slot) if slot is not None else str(cue))
        chosen,ok=QInputDialog.getItem(self,_tr('Conversation music'),
            _tr('Cue played when this NPC starts talking. It is shared by every NPC that uses this handler (0x{0:08X}).').format(self.native_handler),
            names,max(0,min(7,current-1)),False)
        if not ok:return
        cue=int(chosen.split()[0])
        if cue==current:return
        import struct
        changes={}
        for address,_old in sites:
            changes[address]=0x24050000|cue          # addiu a1, zero, cue
        if not changes:return
        if QMessageBox.question(self,_tr('Conversation music'),_tr('Change cue {0} to {1} for every NPC using handler 0x{2:08X}? ({3} instruction(s) in the area file.)').format(current, cue, self.native_handler, len(changes)))!=QMessageBox.StandardButton.Yes:return
        if not self._apply_code(changes):return
        self._music_text=False
        self.page_fields['music'].setText(self.native_music_text() or _tr('None'))
        self.music_player_button.setEnabled(bool(self.native_music_text()))
        self.status.setText(_tr('Conversation music cue is now {0}.').format(cue))

    def show_code(self,c):
        if self.code_edit.isChecked():
            if self._code_done:
                if QMessageBox.question(self,_tr('Unsaved code'),_tr('Discard the code edit?'))!=QMessageBox.StandardButton.Yes:
                    return
            self.code_edit.setChecked(False)
        import struct
        from game.event_preview import native_code,native_code_at
        try:
            text=native_code(self.exe,self.overlay,c)
            if c.opcode==62:
                target=script.code_pointer(c)
                try:text=_tr('Script calls native code at 0x{0:08X}\n\n').format(target)+native_code_at(self.exe,self.overlay,target,160,tag=self._overlay_tag())+'\n\n- dispatcher -\n'+text
                except ValueError as exc:text=_tr('Native code target 0x{0:08X}: {1}\n\n').format(target, exc)+text
            elif c.opcode==21:
                pointer=script.code_pointer(c)
                try:
                    values=struct.unpack('<6h',script.reader(self.exe,self.overlay)(pointer,12))
                    text=_tr('Camera transform at 0x{0:08X}: {1}\n\n').format(pointer, values)+text
                except (ValueError,struct.error):pass
            self.code_preview.setPlainText(text)
        except (ValueError,IndexError) as exc:self.code_preview.setPlainText(str(exc))
        self._sound_buttons()

    def _sound_buttons(self):
        # The dispatcher's listing under a native call is not the block's own code.
        self._code_calls=script.sound_calls(self.code_preview.toPlainText().split('- dispatcher -')[0])
        while self.code_sounds.count():self.code_sounds.takeAt(0).widget().deleteLater()
        for call in self._code_calls:
            button=QPushButton(_tr('▶ Sound 0x{0:02X}').format(call[0]))
            button.setAutoDefault(False)
            button.clicked.connect(lambda _=False,c=call:self.play_call(c))
            self.code_sounds.addWidget(button)

    def play_call(self,call):
        """Play one (sound ID, pitch, volume) a routine asks for."""
        try:
            from game.event_preview import sound_samples
            samples,rate,note=sound_samples(self.exe,self.overlay,self._snd(),self.panel.scene.area_index,*call)
            self.audio.setVolume(1.)
            self.voice_ready((samples,rate,note))
        except Exception as exc:
            QMessageBox.information(self,_tr('Sound'),str(exc))

    def update_path(self,row):
        from game.event_preview import trace
        nodes=self.drafts.get(self.active,())
        start=self.start_position()
        if start is None:self.path_preview.set([],row,None,[],'');return
        steps=trace(nodes,row,start)
        self.path_preview.set(steps,row,start,self.others(),_tr('Page {0}, through #{1:02d}').format(self.active+1, row+1))

    def refresh_preview(self):
        self._refresh_fields()
        c=self.drafts[self.active][self.selected] if self.active is not None and self.selected is not None else None
        if c is None:return
        # The popup's model follows a changed animation number as you drag.
        if c.opcode in ANIMATION_OPS and self.command_dialog.isVisible():self.preview_model_action()

    def _refresh_fields(self):
        self.store_operands()
        if self.selected is not None:
            c=self.drafts[self.active][self.selected]
            self.show_text(c);self.update_path(self.selected);self.show_code(c)
            if self.timeline_box.isChecked():self.apply_timeline(self.selected)
            elif self.autoplay.isChecked() and c.opcode in ANIMATION_OPS|TOMBA_OPS|CAMERA_OPS:self.play_selected()

    def show_text(self,c):
        self.player.stop();self.linked_entry=None
        self.pick_text.setEnabled(c.opcode in (0,1) and script.writable())
        self.goto_txtd.setEnabled(c.opcode in (0,1))
        self.split_text.setEnabled(c.opcode==1 and script.writable())
        self.music_button.setEnabled(c.opcode==11 and c.operands[0]!=0)
        self.text_choices.blockSignals(True);self.text_choices.clear();self.text_choices.blockSignals(False)
        self.text_preview.blockSignals(True);self.text_preview.clear();self.text_preview.blockSignals(False)
        self.text_preview.setReadOnly(True);self.play_voice.setEnabled(False)
        if c.opcode==62:
            block=self.script_block(c)
            self.text_preview.blockSignals(True)
            self.text_preview.setPlainText('◆ '+block.title+'\n\n'+'\n'.join('    '*r.depth+'@>'+r.text for r in block.rows)
                +_tr('\n\nPlay runs the routine and lists what happens.'))
            self.text_preview.blockSignals(False)
            return
        if c.opcode==11:
            self.text_preview.blockSignals(True)
            self.text_preview.setPlainText(script.summary(c)+_tr('\n\nStart stops the area track, letterboxes the view and plays this '
                'sequenced cue. End plays sound 0x7F, lifts the letterbox and restarts the area track.'))
            self.text_preview.blockSignals(False)
            return
        if c.opcode==40:
            o=c.operands
            self.text_preview.blockSignals(True)
            if o[0]==10:
                self.text_preview.setPlainText(self.open_message_note())
            elif o[0] in (2,3):
                name=self.item_name(o[1])
                self.text_preview.setPlainText(_tr('Item message for item {0}').format(o[1])+(f': {name}' if name else '')+
                    (_tr('\nWaits until the message closes.') if o[0]&1 else ''))
            elif o[0] in (0,1):
                line=self.system_message(o[1])
                self.text_preview.setPlainText((_tr('System message {0}: {1}').format(o[1], line) if line else _tr('System message {0} (not in the table)').format(o[1]))
                    +(_tr('\nWaits until the message closes.') if o[0]&1 else '')+_tr('\n\nDouble-click the row to choose another message.'))
            else:
                self.text_preview.setPlainText(_tr('Message mode {0}: payload {1}, {2}.').format(o[0], o[1], o[2]))
            self.text_preview.blockSignals(False)
            return
        if c.opcode not in (0,1):return
        try:
            self.load_bank()
            master=c.operands[0]&0xfff;entry=c.operands[1]
            if master>=len(self.bank['entries']):raise ValueError(_tr('Presentation resource does not resolve to a dialogue master.'))
            self.linked_master=master
            entries=self.bank['entries'][master]['entries']
            self.text_choices.blockSignals(True)
            if entry<0:
                self.text_choices.addItem(_tr('Runtime-selected dialogue - browse candidates'),None)
                for index,value in enumerate(entries):self.text_choices.addItem(_tr('Candidate {0}: ').format(index)+plain_line(value['text']),index)
            elif entry<len(entries):self.text_choices.addItem(_tr('Dialogue entry {0}').format(entry),entry)
            else:raise ValueError(_tr('The dialogue entry is outside this master.'))
            self.text_choices.blockSignals(False);self.choose_text(self.text_choices.currentIndex())
            if entry<0:
                self.text_preview.blockSignals(True);self.text_preview.setPlainText(self.selector_note(entries));self.text_preview.blockSignals(False)
        except (ValueError,OSError,KeyError,IndexError) as exc:
            self.text_choices.blockSignals(False)
            self.text_preview.setPlainText(str(exc))

    def open_message_note(self):
        """What 'wait for the open message to close' waits on: a message
        already on screen, opened before this page's rows run - by the NPC's
        native code or by the page before."""
        head=(_tr('This row shows nothing itself. It waits for a message box that is already open to close. That box was '
              'opened before these rows run - by this NPC’s native code, or by an earlier page.\n\n'))
        cache=getattr(self,'_messages',None)
        if cache is None:cache=self._messages={}
        if self.native_handler not in cache:
            try:cache[self.native_handler]=script.native_messages(self.exe,self.overlay,self.native_handler) if self.native_handler else []
            except Exception:cache[self.native_handler]=[]
        found=cache[self.native_handler]
        if not found:
            return head+_tr('The NPC’s code opens no message with a fixed number that could be found, so which one it is cannot be named here.')
        lines=[]
        for kind,number in found:
            if kind=='system':
                line=self.system_message(number)
                lines.append(_tr('• system message {0}').format(number)+(f': “{line}”' if line else ''))
            elif kind=='item':
                name=self.item_name(number);lines.append(_tr('• item message for item {0}').format(number)+(f' ({name})' if name else ''))
            else:lines.append(_tr('• popup message {0}').format(number))
        return head+_tr('Messages this NPC’s code can open:\n')+'\n'.join(lines)

    def selector_note(self,entries):
        """What picks a runtime-selected entry: the NPC's own code stores it
        into the actor's dialogue selector (+0x7A); the constants it stores,
        the tests that hold there and the line each is."""
        head=(_tr('This line is chosen while the game runs: the NPC’s native code stores the entry number into the actor '
              '(dialogue selector, +0x7A) before the page reads it.\n\n'))
        cache=getattr(self,'_selectors',None)
        if cache is None:cache=self._selectors={}
        if self.native_handler not in cache:
            try:cache[self.native_handler]=script.native_selectors(self.exe,self.overlay,self.native_handler) if self.native_handler else []
            except Exception:cache[self.native_handler]=[]
        found=cache[self.native_handler]
        if not found:
            return head+_tr('No constant is stored there that could be found (the number is computed), so the entry cannot be named here.')
        lines=[]
        for value,_at,conditions in found:
            text=plain_line(entries[value]['text']) if 0<=value<len(entries) else _tr('(outside this dialogue)')
            when=('  when '+'; '.join(conditions[:3])) if conditions else ''
            lines.append(_tr('• entry {0}: “{1}”{2}').format(value, text, when))
        return head+_tr('Entries it can pick:\n')+'\n'.join(lines)

    PROGRESS_OPS={4:0,6:1,12:1,43:1}      # op: the operand holding the progress index

    def progress_note(self,c):
        """Who else sets the area-progress byte this row uses."""
        index=c.operands[self.PROGRESS_OPS[c.opcode]]
        writers=getattr(self,'_writers',None)
        if writers is None:
            if not getattr(self,'_writers_job',None):
                self._writers_job=job=ProgressDecode(self.panel.scene,self.exe,self.overlay,self)
                job.decoded.connect(self._writers_ready);job.start()
            return _tr('Area progress[{0}] is one of the game’s story bytes for this area. Looking up which rows set it…').format(index)
        rows=writers.get(index,[])
        head=_tr('Area progress[{0}] is one of the game’s story bytes for this area (it has no name in the game).').format(index)
        if not rows:return head+_tr(' No script row in this area sets it; native code sets it.')
        return head+_tr(' Set by: ')+'; '.join(_tr('{0} page {1} row {2} ({3})').format(label, page, row, text) for label,page,row,text in rows[:8])+(' …' if len(rows)>8 else '')

    def _writers_ready(self,result):
        self._writers,_error=result
        self._writers_job=None
        if self.selected is not None and self.active in self.drafts:
            nodes=self.drafts[self.active]
            if self.selected<len(nodes) and nodes[self.selected].opcode in self.PROGRESS_OPS:
                self.status.setText(self.progress_note(nodes[self.selected]))

    def update_enabled(self):
        enabled=self.active is not None and script.writable()
        nodes=self.drafts.get(self.active,())
        c=nodes[self.selected] if enabled and self.selected is not None and self.selected<len(nodes) else None
        self.add.setEnabled(c is not None)
        self.add_after.setEnabled(c is not None and c.fallthrough is not None)
        self.remove.setEnabled(c is not None and c.branch is None and c.fallthrough is not None)
        self.up.setEnabled(c is not None and self.selected>0)
        self.down.setEnabled(c is not None and self.selected<len(nodes)-1)
        self.revert.setEnabled(enabled and self.active in self.originals and nodes!=self.originals[self.active])
        self.save.setEnabled(enabled and (self.shared.isChecked() or self._unsaved_page_edits()))

    def _edit(self,action,row):
        if self.selected is None:return
        self.store_operands()
        self.remember()
        try:action()
        except ValueError as exc:self.status.setText(str(exc));return
        self.selected=None;self.populate(row)

    # --- undo / redo: whole-editor snapshots (pages and dialogue text) ---

    def _snapshot(self):
        return (deepcopy(self.drafts),deepcopy(self.bank) if self.bank is not None else None,
                self.active,self.selected)

    def remember(self):
        self._undo.append(self._snapshot());del self._undo[:-200]
        if not getattr(self,'_stepping',False):self._redo.clear()
        self._undo_state()

    def _undo_state(self):
        if hasattr(self,'undo_button'):
            self.undo_button.setEnabled(bool(self._undo));self.redo_button.setEnabled(bool(self._redo))

    def undo(self):self._step(self._undo,self._redo)
    def redo(self):self._step(self._redo,self._undo)

    def _step(self,source,target):
        self._stepping=True
        try:self.store_operands()
        finally:self._stepping=False
        if not source:return
        target.append(self._snapshot())
        drafts,bank,active,selected=source.pop()
        self.drafts=drafts
        if bank is not None:
            # Keep the same dict: the text editor's pending edits share it.
            if self.bank is None:self.bank=bank
            else:self.bank.clear();self.bank.update(bank)
        self.linked_entry=None;self._text_session=None
        self.selected=None
        if active is not None and active!=self.active:
            self.pages.blockSignals(True);self.pages.setCurrentIndex(active);self.pages.blockSignals(False)
            self.active=active
        self.populate(selected or 0);self._undo_state()

    def _new_operands(self,data):
        if isinstance(data,tuple):return data
        return data,script.INSERTABLE.get(data,(0,0,0))

    def _text_operands(self,opcode,values):
        """A new Show text: the picked line, with the flags and behaviour of
        one this NPC already uses, so it presents the way its others do."""
        template=next((c.operands for nodes in self.drafts.values() for c in nodes if c.opcode==opcode),None)
        picked=self.pick_dialogue()
        if picked is None:return None
        master,entry=picked
        values=list(template or values)
        values[0]=(values[0]&~0xfff)|master;values[1]=entry
        return tuple(values)

    def insert(self,after=False,data=None):
        """Insert a command before (or after) the selected row: `data`, or
        what is picked in the Event Command window."""
        button=self.add_after if after else self.add
        if self.selected is None or not button.isEnabled():return
        if data is None:
            dialog=EventCommandDialog(self,self.command_choices,_tr('Event Command - insert after') if after else _tr('Event Command'))
            if not dialog.exec() or dialog.choice is None:return
            data=dialog.choice
        if data in ('If event state…','If area progress…'):
            self.insert_if(44 if data=='If event state…' else 43,self.selected);return
        if data=='Move / Turn…':
            dialog=MoveTurnDialog(self)
            if not dialog.exec() or dialog.choice is None:return
            data=dialog.choice
        row=self.selected;opcode,values=self._new_operands(data)
        if opcode in (0,1):
            values=self._text_operands(opcode,values)
            if values is None:return
        if after:self._edit(lambda:script.insert_after(self.drafts[self.active],row,opcode,values),row+1)
        else:self._edit(lambda:script.insert_before(self.drafts[self.active],row,opcode,values),row)

    def insert_after(self):self.insert(after=True)

    def delete_if_allowed(self):
        if self.remove.isEnabled():self.delete()

    def move_if_allowed(self,delta):
        if (self.up if delta<0 else self.down).isEnabled():self.move(delta)

    def edit_row(self):
        """Double-click / Space: edit the command - its dialogue for text,
        else its first parameter."""
        if self.selected is None:return
        c=self.drafts[self.active][self.selected]
        if c.opcode==13 and c.operands[0]&0xff==0:
            page=self.conversation_page(c.operands[1])
            if page is not None:self.pages.setCurrentIndex(page);return
        self.open_command()

    def choose_for_row(self):
        c=self.drafts[self.active][self.selected] if self.selected is not None else None
        if c is not None and c.opcode==40:self.choose_message()
        else:self.choose_dialogue()

    def open_command(self):
        """The command popup: parameters plus the panes this command uses."""
        if self.selected is None:return
        nodes=self.drafts[self.active];row=self.selected;c=nodes[row]
        before=(self._snapshot(),len(self._undo),list(self._redo))
        self.select_action(row)
        if c.opcode==46:self.open_sound(row);return
        tabs=self.preview_tabs
        wanted={0:c.opcode in TEXT_TAB_OPS or c.opcode in MODEL_TAB_OPS or c.opcode in ANIMATION_OPS,
                1:c.opcode in PATH_TAB_OPS,2:True}
        for index,shown in wanted.items():tabs.setTabVisible(index,shown)
        tabs.setCurrentIndex(next(i for i in (0,1,2) if wanted[i]))
        if c.opcode==40 and c.operands[0] in (0,1):self.pick_text.setText(_tr('Choose message…'));self.pick_text.setEnabled(True)
        else:self.pick_text.setText(_tr('Choose dialogue…'))
        # The line is edited right here; OK writes it.
        editable=c.opcode in (0,1) and self.linked_entry is not None
        original=self.text_preview.toPlainText() if editable else None
        self.text_preview.setReadOnly(not editable)
        self.command_dialog.title.setText(f'{row+1:02d}  {self.describe(c)}')
        self.command_dialog.setWindowTitle(_tr('Edit Command - {0}').format(c.label))
        if c.opcode in ANIMATION_OPS and self.autoplay.isChecked():self.preview_model_action()
        kept=self.command_dialog.exec()
        self.text_preview.setReadOnly(True)
        if not kept:
            snapshot,undo_length,redo=before
            drafts,bank,active,selected=snapshot
            self.fields=[]
            self.drafts=drafts
            if bank is not None and self.bank is not None:self.bank.clear();self.bank.update(bank)
            del self._undo[undo_length:];self._redo[:]=redo;self._undo_state()
            self.selected=None;self.populate(row);return
        self.store_operands()
        c=self.drafts[self.active][self.selected if self.selected is not None else row]
        if editable and self.text_preview.toPlainText()!=original and self.linked_entry is not None:
            entry=self.text_choices.currentData()
            if entry is not None:self.apply_text(c,self.linked_master,entry,self.text_preview.toPlainText());return
        keep=self.selected if self.selected is not None else row;self.selected=None;self.populate(keep)

    def open_sound(self,row):
        """"Play sound" needs no previews: a list of sounds and a Play button."""
        from gui.level.sound_picker import SoundDialog
        o=self.drafts[self.active][row].operands
        dialog=SoundDialog(self,o[0],o[1],o[2])
        if not dialog.exec() or dialog.number() is None:return
        for box,value in zip(self.fields,((o[0]&~255)|dialog.number(),dialog.pitch.value(),dialog.volume.value())):
            box.setValue(value)
        self.store_operands();self.selected=None;self.populate(row)

    def row_menu(self,pos):
        item=self.actions.itemAt(pos)
        if item is not None:self.actions.setCurrentItem(item)
        menu=QMenu(self)
        for text,keys,slot,enabled in ((_tr('Insert…'),'Ins',lambda:self.insert(),self.add.isEnabled()),
                                       (_tr('Insert After…'),'',self.insert_after,self.add_after.isEnabled()),
                                       (_tr('Edit'),'Space',self.edit_row,self.selected is not None),
                                       (None,None,None,None),
                                       (_tr('Delete'),'Del',self.delete,self.remove.isEnabled()),
                                       (_tr('Move Up'),'Ctrl+Up',lambda:self.move(-1),self.up.isEnabled()),
                                       (_tr('Move Down'),'Ctrl+Down',lambda:self.move(1),self.down.isEnabled()),
                                       (None,None,None,None),
                                       (_tr('Play'),'',lambda:self.play_selected(manual=True),self.selected is not None),
                                       (None,None,None,None),
                                       (_tr('Undo'),'Ctrl+Z',self.undo,bool(self._undo)),
                                       (_tr('Redo'),'Ctrl+Y',self.redo,bool(self._redo))):
            if text is None:menu.addSeparator();continue
            action=menu.addAction(text+(f'\t{keys}' if keys else ''));action.setEnabled(enabled)
            action.triggered.connect(lambda _=False,f=slot:f())
        menu.exec(self.actions.viewport().mapToGlobal(pos))

    def show_help(self):
        QMessageBox.information(self,_tr('Event Editor'),
            _tr('Event pages are the native scripts this entity’s code loads. Each runs top to bottom; '
            'rows with ⟶ jump, ◁ marks where jumps land, ■ ends the script. Quest selection and '
            'handler-side actions stay in native code.\n\n'
            'Ins: insert a command (Event Command window)\n'
            'Space / double-click: edit the command\n'
            'Del: delete    Ctrl+Up / Ctrl+Down: move\n'
            'Ctrl+Z / Ctrl+Y: undo / redo\n'
            'Right-click a row for the same commands.\n\n'
            'OK applies and closes; Apply writes and keeps the editor open. '
            'Writing needs “Apply shared script binding…” ticked.'))

    def edit_text_popup(self,command=None):
        """Show Text: the line in a window of its own, edited in place;
        picking another line there re-points the command."""
        c=command or self.drafts[self.active][self.selected]
        try:self.load_bank()
        except (ValueError,OSError,KeyError) as exc:self.status.setText(str(exc));return False
        master=c.operands[0]&0xfff;entry=c.operands[1]
        if entry<0:
            entry=self.text_choices.currentData() if self.text_choices.currentData() is not None else 0
        dialog=ShowTextDialog(self,self.bank,master,entry)
        if not dialog.exec():return False
        self.apply_text(c,dialog.master,dialog.entry,dialog.text.toPlainText())
        return True

    def apply_text(self,c,master,entry,text):
        """Show Text's OK: the line's text, and the command pointed at it.
        A runtime-selected entry (-1) keeps choosing at run time."""
        self.store_operands();self.remember()
        line=self.bank['entries'][master]['entries'][entry]
        if text!=line['text']:line['text']=text
        values=c.operands
        if (values[0]&0xfff)!=master or (values[1]>=0 and values[1]!=entry):
            values[0]=(values[0]&~0xfff)|master
            if values[1]>=0:values[1]=entry
            c.set_operands(values)
        row=self.selected;self.selected=None;self.populate(row)

    def choose_message(self):
        c=self.drafts[self.active][self.selected]
        self.system_message(0)
        if not self._messages:self.status.setText(_tr('The System message table was not found.'));return
        dialog=MessagePicker(self,self._messages,c.operands[1])
        if not dialog.exec() or dialog.list.currentRow()<0:return
        self.store_operands();self.remember()
        values=c.operands;values[1]=dialog.list.currentRow();c.set_operands(values)
        row=self.selected;self.selected=None;self.populate(row)

    def insert_if(self,opcode,row):
        """Insert If <test>: the rows from here run while it fails; when it
        holds the script jumps to the row asked for."""
        nodes=self.drafts[self.active]
        target,ok=QInputDialog.getInt(self,_tr('If'),_tr('When the test holds, jump to row (the If block ends there):'),
                                      min(row+2,len(nodes)),1,len(nodes))
        if not ok:return
        values=(0,0,255) if opcode==44 else (0,0,0)
        self._edit(lambda:script.insert_branch(nodes,row,opcode,values,target-1),row)
        self.status.setText(_tr('If inserted: set its test in the parameters. Rows up to the jump target are the block.'))

    def pick_dialogue(self,master=None,entry=None):
        """(master, entry) chosen from the area's TXTD, or None."""
        try:self.load_bank()
        except (ValueError,OSError,KeyError) as exc:
            QMessageBox.warning(self,_tr('No dialogue'),str(exc));return None
        dialog=DialoguePicker(self,self.bank,master,entry)
        return dialog.chosen() if dialog.exec() else None

    def choose_dialogue(self):
        if self.selected is None:return
        self.store_operands();c=self.drafts[self.active][self.selected]
        picked=self.pick_dialogue(c.operands[0]&0xfff,max(c.operands[1],0))
        if picked is None:return
        values=c.operands;values[0]=(values[0]&~0xfff)|picked[0];values[1]=picked[1]
        self.remember();c.set_operands(values);row=self.selected;self.selected=None;self.populate(row)

    def go_to_txtd(self):
        """Show the area's dialogue file in the Indexed View, on this line."""
        window=self.panel.window()
        try:self.load_bank()
        except (ValueError,OSError,KeyError) as exc:
            self.status.setText(str(exc));return
        if not hasattr(window,'reveal_address'):
            self.status.setText(_tr('The main window cannot show IDX files here.'));return
        scene=self.panel.scene
        locations=getattr(window,'address_locations',{}).get(self.bank_address) or []
        prefer=next((tuple(l) for l in locations if tuple(l)[0]==scene.chunk_index),None)
        if not window.reveal_address(self.bank_address,prefer):
            self.status.setText(_tr('This dialogue file has no row in the Indexed View.'));return
        c=self.drafts[self.active][self.selected] if self.selected is not None else None
        if c is not None and c.opcode in (0,1):
            master,entry=c.operands[0]&0xfff,max(c.operands[1],0)
            if self.linked_entry is not None and self.text_choices.currentData() is not None:
                entry=self.text_choices.currentData()
            viewer=getattr(window,'txtd_viewer',None)
            if viewer is not None:QTimer.singleShot(0,lambda:viewer.select_entry(master,entry))
        window.raise_();window.activateWindow()

    # --- previews on selection ---

    def row_chosen(self,row):
        self.select_action(row)
        if self.timeline_box.isChecked():self.apply_timeline(row)
        elif self.autoplay.isChecked():self.play_selected()

    # --- script blocks ---

    def toggle_blocks(self,_on):
        self.block_player.stop()
        nodes=self.drafts.get(self.active,())
        for n,parts in enumerate(self.row_parts(nodes)):
            item=self.actions.item(n)
            if item is not None:self._fill_row(item,parts)
        self.actions.doItemsLayout()

    def run_block(self,row):
        """Simulate the selected block's routine and play it back."""
        nodes=self.drafts.get(self.active,())
        c=nodes[row]
        key=(c.raw,hash(self.overlay),self.is_conversation())
        if key in self._simulated:self._show_block(row,self._simulated[key]);return
        if self.block_job is not None and self.block_job.isRunning():return
        animations=self.bindings[self.active].animations if self.active is not None else None
        job=BlockDecode(self.panel.scene,self.instance,c,animations,self.is_conversation(),self)
        job.key,job.row=key,(self.active,row)
        self.block_job=job;job.decoded.connect(self._block_decoded);job.start()
        self.status.setText(_tr('Previewing: setting up the area to run this block…'))

    def _block_decoded(self,result):
        job=self.sender();result,error=result
        if job is not self.block_job:return
        self.block_job=None
        if not self.isVisible() and result is None:return
        if result is None:self.status.setText(_tr('Block not simulated: {0}').format(error));return
        self._simulated[job.key]=result
        if job.row==(self.active,self.selected):self._show_block(self.selected,result)
        elif self.selected is not None and self.drafts[self.active][self.selected].opcode==62:self.run_block(self.selected)

    def _show_block(self,row,result):
        self.text_preview.setPlainText(script_blocks.log_text(result))
        self.status.setText(_tr('Previewing {0:.1f} s of this block: {1}.').format(result["ticks"] / 30, result["ended"]))
        self.block_player.play(row,result)

    # --- simulation: where the events so far leave things ---

    def start_yaw(self):
        """The entity's own facing before any preview, in game units."""
        from game.actor_assembly import degrees_to_units
        saved=getattr(getattr(self,'viewport',None),'entity',None)
        found=baked_facing(saved['assembly'] if saved else getattr(self.instance,'assembly',None))
        base=getattr(getattr(self,'viewport',None),'base',None)
        angle=base[0][3] if base is not None else getattr(self.instance,'angle',0)
        if found is not None:
            pose_yaw,facing=found
            return (facing+degrees_to_units(angle or 0)-pose_yaw)&0xfff
        return degrees_to_units(angle or 0)

    TOMBA_DISTANCE = 380    # assumed stand-off when a page gives no position: Zippo stands 190 from Tomba, so any less puts him inside the NPC

    def tomba_state(self,nodes,row,yaw_row=None):
        """(position, yaw, animation ID, how found) of Tomba after rows
        0..row: placed by the page's own commands, facing the entity, in
        the last Tomba animation the page started (else idle, 0x02)."""
        position,how=self.tomba_position(nodes,row)
        if position is None:return None,0,2,how
        animation=2
        for c in nodes[:row+1]:
            o=c.operands
            if c.opcode==55 and o[1]>=0:animation=o[1]
            elif c.opcode in (57,58) and o[2]>=0 and not (c.opcode==58 and o[0]&0x7fff==2):animation=o[2]
        entity=self.state_at(nodes,row)[0] or position
        yaw=yaw_toward(position,entity)
        if self.state_at(nodes,row)[0] is not None:
            yaw=self.yaws_at(nodes,row if yaw_row is None else yaw_row)[0]['tomba']
        return position,yaw,animation,how

    def tomba_result(self,animation):
        """tomba_frames for `animation`, cached; None if it cannot be posed."""
        if animation not in self._tomba_cache:
            try:
                from game.event_preview import tomba_frames
                self._tomba_cache[animation]=tomba_frames(self.panel.scene,animation)
            except Exception as exc:
                self._tomba_cache[animation]=None;self._tomba_error=str(exc)
        return self._tomba_cache[animation]

    def show_tomba(self,nodes,row,yaw_row=None):
        position,yaw,animation,how=self.tomba_state(nodes,row,yaw_row)
        result=self.tomba_result(animation)
        if result is None:return ''
        idle=self.tomba_result(2) or result
        self.viewport.show_tomba(position,yaw,result,-idle['feet'])
        return how

    def tomba_position(self,nodes,row):
        """Where Tomba is taken to stand by row `row`: Set Tomba location
        if the page has run one, else the entity plus the page's interaction
        offset (f_UpdateScriptedInteractionApproach keeps the actor at Tomba
        minus that offset). (position, how it was found)."""
        start=self.start_position()
        if start is None:
            # Area scripts stand nowhere: take where the page puts Tomba,
            # else the first point its camera is told to look at.
            for c in nodes[:row+1]:
                o=c.operands
                if c.opcode==54:return (float(o[1]),float(o[2]),float(o[3] if c.extended else 0)),_tr('Tomba placed by Set Tomba location.')
            for c in nodes:
                o=c.operands
                if c.opcode==22 and o[2]==0 and c.extended:return (float(o[3]),float(o[4]),float(o[5])),_tr('Tomba assumed at the camera’s focus.')
            return None,''
        found=None;offset=None
        for c in nodes[:row+1]:
            o=c.operands
            if c.opcode==54:found=[o[1],o[2],o[3] if c.extended else start[2]]
            elif c.opcode==49:           # Move Tomba along X or depth
                found=list(found or self._tomba_default(start)[0])
                found[0 if o[1]==0 else 2]=o[2]
        for c in nodes:
            o=c.operands
            if c.opcode==16:offset=o[:3];break
            if c.opcode==13 and o[2]&4 and c.extended:offset=o[3:6];break
        if found:return self._settled(tuple(float(v) for v in found)),_tr('Tomba placed by Set Tomba location.')
        if offset:return self._settled(tuple(s+o for s,o in zip(start,offset))),_tr('Tomba at the entity plus the page’s interaction / conversation offset.')
        spot,grounded=self._tomba_default(start)
        return spot,(_tr('No Tomba position on this page: Tomba is assumed about {0} units from the entity, ').format(self.TOMBA_DISTANCE)
                     +(_tr('standing on the nearest collision floor.') if grounded else _tr('on the side the viewport looks from (no collision floor found near it).')))

    def _ground(self,point,reach=400,rise=320):
        """`point` (game axes) moved onto the nearest collision cell and down
        (or up) to its floor - LevelScene.pickup_position, as a dropped
        chest is - or None when no floor is within `reach` / `rise`."""
        import math
        from gui.level.level_scene import view_point
        scene=self.panel.scene
        if not hasattr(scene,'pickup_position'):return None
        try:view,_plane=scene.pickup_position(view_point(point),snap_ground=True,view=getattr(self.instance,'scene',None))
        except Exception:return None
        ground=(view[2],-view[1],view[0])                     # view -> game axes
        if math.hypot(ground[0]-point[0],ground[2]-point[2])>reach or abs(ground[1]-point[1])>rise:return None
        return ground

    def _settled(self,point):
        """A position the page gives: kept, its height put on a floor right there."""
        # An entity can stand well above the floor (a man on a chest, 300 up): Tomba beside it is on the floor.
        ground=self._ground(point,reach=96,rise=640)
        return (point[0],ground[1],point[2]) if ground else point

    def _tomba_default(self,start):
        """No position on the page: Tomba stands TOMBA_DISTANCE from the
        entity, on the first spot round it - starting in front of it - that
        lands on a collision floor near the entity's height.
        (position, grounded). Fixed once found, so it does not jump."""
        import math
        if getattr(self,'_tomba_spot',None) is not None:return self._tomba_spot
        # In front of the NPC, the way it faces at rest: it was turned to whoever walked up to it. The
        # viewport camera used to decide this, so the same page faced a different way from every angle.
        side=-self.start_yaw()*2*math.pi/4096              # inverse of yaw_toward
        for turn in (0,30,-30,60,-60,90,-90,120,-120,150,-150,180):
            a=side+math.radians(turn)
            for distance in (self.TOMBA_DISTANCE,self.TOMBA_DISTANCE*0.6,self.TOMBA_DISTANCE*1.4):
                ground=self._ground((start[0]+distance*math.cos(a),start[1],start[2]+distance*math.sin(a)),reach=96,rise=640)
                if ground is not None:
                    self._tomba_spot=(ground,True);return self._tomba_spot
        self._tomba_spot=((start[0]+self.TOMBA_DISTANCE*math.cos(side),start[1],start[2]+self.TOMBA_DISTANCE*math.sin(side)),False)
        return self._tomba_spot

    def state_at(self,nodes,row):
        """(position, yaw or None) of the entity after rows 0..row."""
        from game.event_preview import trace
        start=self.start_position()
        if start is None or row<0:return start,None
        position=start;yaw=None;turns=False
        steps={}
        for s in trace(nodes,row,start):
            if s[1] in ('move','set'):steps[s[0]]=s[3]
        for n,c in enumerate(nodes[:row+1]):
            if n in steps:position=tuple(float(v) for v in steps[n])
            o=c.operands
            if c.opcode in (31,58,59):turns=True
        if turns:
            tomba=self.tomba_position(nodes,row)[0]
            yaw=self._yaws(nodes,row,{'self':position,'tomba':tomba,'zippo':None})['self']
        return position,yaw

    def _yaws(self,nodes,row,positions):
        """Where the entity, Zippo and Tomba face after rows 0..row (game
        units): from their usual defaults, turned by the page's own turn rows."""
        entity,tomba,zippo=positions.get('self'),positions.get('tomba'),positions.get('zippo')
        yaws={'self':self.start_yaw(),
              'tomba':yaw_toward(tomba,entity) if tomba and entity else 0,
              'zippo':yaw_toward(zippo,tomba) if zippo and tomba else 0}
        for c in nodes[:row+1]:
            o=c.operands
            if c.opcode in (31,58,59):
                for who,target,_step in script.turn_plan(c,positions):yaws[who]=target
            elif c.opcode in (52,56) and entity and tomba:
                mode=o[0]&0xF if c.opcode==52 else 1
                if mode==0:yaws['tomba']=o[1]&0xfff
                elif mode in (1,2):yaws['tomba']=(yaw_toward(tomba,entity)-(0x800 if mode==2 else 0))&0xfff
        return yaws

    def yaws_at(self,nodes,row):
        """(yaws, positions) of the entity, Zippo and Tomba after rows 0..row."""
        position=self.state_at(nodes,row)[0]
        tomba=self.tomba_position(nodes,row)[0]
        positions={'self':position,'tomba':tomba,'zippo':None}
        if position is not None and tomba is not None:
            first=self._yaws(nodes,row,positions)
            flags=0;offset=None
            for c in nodes[:row+1]:
                if c.opcode==13:
                    flags=c.operands[2]
                    if flags&4 and c.extended:offset=tuple(c.operands[3:6])
            from game.event_preview import zippo_position
            positions['zippo']=zippo_position(tomba,first['tomba'],flags,offset)
        return self._yaws(nodes,row,positions),positions

    def turn_entries(self,nodes,row):
        """[(who, yaw before, yaw after, step, position)] for a turn row."""
        c=nodes[row]
        if c.opcode not in (31,58,59):return []
        after,positions=self.yaws_at(nodes,row)
        before,_=self.yaws_at(nodes,row-1)
        return [(who,before[who],after[who],step,positions.get(who))
                for who,_target,step in script.turn_plan(c,positions) if positions.get(who) is not None]

    def timeline_toggled(self,on):
        self.viewport.set_timeline(on)
        if on and self.selected is not None:self.apply_timeline(self.selected)
        elif not on:self.status.setText(_tr('Simulation preview off: the entity and camera are back where they were.'))

    def apply_timeline(self,row):
        """Stand everything as of the row before, then play this row."""
        nodes=self.drafts.get(self.active,())
        if not 0<=row<len(nodes):return
        self.block_player.stop()
        self.store_operands()
        position,yaw=self.state_at(nodes,row-1)
        self.viewport.show_state(position,self.start_yaw() if yaw is None else yaw)
        tomba,_=self.tomba_position(nodes,row)
        if not self.viewport.play(nodes,row,tomba):
            position,yaw=self.state_at(nodes,row)
            self.viewport.show_state(position,self.start_yaw() if yaw is None else yaw)
        turning=nodes[row].opcode in (31,58,59)    # these animate from where the row before left them
        how=self.show_tomba(nodes,row,row-1 if turning else None)
        key=tuple(x.raw for x in nodes[:row+1] if x.opcode in CAMERA_OPS or x.opcode==54)
        if nodes[row].opcode in CAMERA_OPS or (key and key!=self._camera_key):
            self._camera_key=key;self.run_camera(row)
        self.simulate_actors(nodes,row,row-1 if turning else None)
        c=nodes[row]
        if c.opcode==62:self.run_block(row);return
        if self.autoplay.isChecked():
            if c.opcode in TOMBA_OPS and c.opcode!=57 and c.opcode!=58:self.preview_tomba_animation()
            elif c.opcode in ANIMATION_OPS:self.preview_model_action()
        previews=(_tr('Previewing: '),_tr('Previewing: setting up the area to run this block…'),
                  _tr('Previewing in the viewport: {0} over {1:.2f} s'),_tr('Previewing {0:.1f} s of this block: {1}.'),
                  _tr('Previewing the camera: '))
        if not self.status.text().startswith(tuple(p.split('{')[0] or p for p in previews)):
            self.status.setText(_tr('Simulation: as the page stands after row {0:02d}. {1} Closing the editor puts everything back.').format(row+1, how))

    # --- who animates what at this point of the page ---

    def is_conversation(self):
        b=self.bindings[self.active] if self.active is not None else None
        return bool(b is not None and b.table)

    def animations_at(self,nodes,row):
        """(entity animation or None for its rest pose, Zippo animation or
        None, Zippo shown?) after rows 0..row. Bit 0x8000 / bit 1 commands
        animate Zippo (src_CurrentScriptActor); on a conversation page the
        script runs on Zippo, so every animation is his."""
        entity=None;zippo=None;talking=self.is_conversation();self._blend={'zippo':4,'self':4}
        for n,c in enumerate(nodes[:row+1]):
            o=c.operands;op=c.opcode
            if op in (9,13):talking=True      # a conversation is under way
            if op in (31,59) and o[0]&0x8000:talking=True
            target=None;anim=None
            if op==30:target,anim=('zippo' if o[0]&1 else 'self'),o[1]
            elif op==1:
                target=('zippo' if o[0]&0x8000 else 'self')
                # The gesture shows while its line is up, then rest (unless 0x4000).
                anim=o[2] if n==row or o[0]&0x4000 else -1
            elif op in (57,58) and not (op==58 and o[0]&0x7fff==2):target,anim=('zippo' if o[0]&0x8000 else 'self'),o[1]
            if target is None:continue
            if self.is_conversation():target='zippo'
            if target=='zippo':talking=True      # a row that moves or speaks for Zippo brings him on
            value=None if anim is None or anim<0 else anim
            self._blend[target]=o[2] if op==30 else 4      # ticks it eases in (op 30 gives them)
            if target=='zippo':zippo=value
            else:entity=value
        return entity,zippo,talking

    def simulate_actors(self,nodes,row,yaw_row=None):
        """Loop the entity's animation of the moment in the viewport, and
        stand Zippo by Tomba while a conversation runs."""
        before=self.animations_at(nodes,row-1) if row>0 else (None,None,False)
        entity,zippo,talking=self.animations_at(nodes,row)
        blend=dict(self._blend)
        # Ease out of the animation on screen - whichever way the timeline was stepped.
        shown=getattr(self,'_on_screen',None) or {}
        came_from={'self':shown.get('self',before[0]),'zippo':shown.get('zippo',before[1])}
        if self.is_conversation():entity=None
        self._on_screen={'self':entity,'zippo':zippo}
        # Same animation as the row before: let it keep playing, not restart.
        playing=lambda who:'frames' in (getattr(self.viewport,who,None) or {})
        if entity is None:self.viewport.stop_entity_animation()
        elif entity==shown.get('self') and playing('entity'):pass
        else:self._with_frames('self',entity,lambda r:self.viewport.show_entity_animation(r[0],r[1]),
                               previous=came_from['self'],blend=blend['self'])
        if not talking:self.viewport.hide_zippo();return
        tomba,tomba_yaw,_anim,_how=self.tomba_state(nodes,row)
        if tomba is None:self.viewport.hide_zippo();return
        flags=0;offset=None
        for c in nodes[:row+1]:
            if c.opcode==13:
                flags=c.operands[2]
                if flags&4 and c.extended:offset=tuple(c.operands[3:6])
        from game.event_preview import zippo_position
        place=zippo_position(tomba,tomba_yaw,flags,offset)
        facing=yaw_toward(place,tomba)
        if self.state_at(nodes,row)[0] is not None:
            # The same Zippo position the turns were worked out against, so "face each other" lines up.
            yaws,positions=self.yaws_at(nodes,row if yaw_row is None else yaw_row)
            facing=yaws['zippo']
            if positions.get('zippo') is not None:place=positions['zippo']
        spot=(tuple(place),facing);kept=getattr(self,'_zippo_at',None)==spot and zippo==shown.get('zippo')
        self._zippo_at=spot
        if kept and playing('zippo'):return
        self._with_frames('zippo',zippo or 0,lambda r:self.viewport.show_zippo(place,facing,r[0],r[1],r[2],r[3]),
                          previous=came_from['zippo'],blend=blend['zippo'])

    def zippo_animation_of(self,c):
        """The animation a command plays on Zippo, or None if it plays on
        the entity (or none). Conversation pages run on Zippo."""
        o=c.operands;talking=self.is_conversation()
        if c.opcode==30 and (o[0]&1 or talking):return o[1] if o[1]>=0 else None
        if c.opcode==1 and (o[0]&0x8000 or talking):return o[2] if o[2]>=0 else None
        if c.opcode in (57,58) and (o[0]&0x8000 or talking) and not (c.opcode==58 and o[0]&0x7fff==2):
            return o[1] if o[1]>=0 else None
        return None

    def _with_frames(self,who,animation,show,viewport=True,previous=None,blend=4):
        """Run `show((frames, loop))` with the frames, decoding them first
        (in the background, once per animation and the one it follows)."""
        cache=self._zippo_frames if who=='zippo' else self._entity_frames
        key=(animation,previous if previous!=animation else None,blend)
        if key[1] is None:key=(animation,None,0)
        if key in cache:
            if cache[key][0]:show(cache[key])
            return
        animations=self.bindings[self.active].animations if self.active is not None else None
        job=FramesDecode(self.panel.scene,self.instance,animation,who,animations,self,previous=key[1],blend=key[2])
        job.who,job.animation,job.key,job.show,job.row=who,animation,key,show,(self.active,self.selected)
        job.viewport=viewport
        self.frames_jobs.append(job);job.decoded.connect(self._frames_decoded);job.start()

    def _frames_decoded(self,result):
        job=self.sender()
        if job in self.frames_jobs:self.frames_jobs.remove(job)
        if job is None:return
        frames,loop,error,origin,yaw=result
        entry=(frames,loop,origin if origin is not None else (0.0,0.0,0.0),yaw or 0)
        (self._zippo_frames if job.who=='zippo' else self._entity_frames)[job.key]=entry
        if error:self.status.setText(_tr('{0} not simulated: {1}').format(_tr("Zippo") if job.who=="zippo" else _tr("Animation"), error))
        if frames and job.row==(self.active,self.selected) and (self.timeline_box.isChecked() or not job.viewport):job.show(entry)

    def run_camera(self,row):
        """The game's own camera code over rows 0..row (background)."""
        nodes=self.drafts.get(self.active,())
        tomba,_=self.tomba_position(nodes,row)
        if tomba is None or getattr(self.viewport.viewer(),'camera_controls',None) is None:return
        scene=self.panel.scene
        if not hasattr(scene,'chunk_index'):return
        job=CameraDecode(scene,nodes,row,tomba,self);job.key=(self.active,row,tuple(c.raw for c in nodes[:row+1]))
        job.animate=nodes[row].opcode in CAMERA_OPS
        self.camera_job=job;job.decoded.connect(self._camera_decoded);job.start()

    def _camera_decoded(self,result):
        job=self.camera_job
        if job is None or not self.isVisible():return
        nodes=self.drafts.get(self.active,())
        if job.key!=(self.active,self.selected,tuple(c.raw for c in nodes[:(self.selected or 0)+1])):return
        path,note=result
        if not path:self.status.setText(_tr('Camera simulation failed: {0}').format(note));return
        self.viewport.show_camera(path,job.animate)
        if job.animate:self.status.setText(_tr('Previewing the camera: ')+note+' '+self.tomba_position(nodes,self.selected)[1])

    def play_selected(self,manual=False):
        """Preview the selected action - once."""
        if self.selected is None:return
        self.store_operands()
        nodes=self.drafts[self.active];c=nodes[self.selected]
        if self.timeline_box.isChecked():self.apply_timeline(self.selected);return
        if c.opcode==62:
            self.viewport.reset();self.run_block(self.selected)
            if manual and self._code_calls:self.play_call(self._code_calls[0])
            return
        self.block_player.stop()
        tomba,_=self.tomba_position(nodes,self.selected)
        if c.opcode in CAMERA_OPS:self.run_camera(self.selected);return
        if self.viewport.play(nodes,self.selected,tomba):
            if c.opcode==58:self.show_tomba(nodes,self.selected);self.preview_model_action()
            return
        if c.opcode in TOMBA_OPS|TOMBA_PLACE_OPS:
            how=self.show_tomba(nodes,self.selected)
            if how:self.status.setText(_tr('Tomba in the viewport (pink): ')+how)
        if c.opcode==55:self.preview_tomba_animation();return
        if c.opcode==11:
            if c.operands[0]:self.play_music()
            else:self.player.stop();self.status.setText(_tr('Conversation music ends here; the area track resumes.'))
        elif c.opcode in ANIMATION_OPS:self.preview_model_action()
        elif c.opcode==46:self.play_sound()
        elif c.opcode==47 or (c.opcode in (0,1) and self.play_voice.isEnabled()):
            if getattr(self.panel.window(),'current_iso_path',None) or manual:self.decode_voice()

    def split_presentation(self):
        if self.selected is None:return
        row=self.selected
        self._edit(lambda:script.split_presentation(self.drafts[self.active],row),row)
        if self.drafts[self.active][row].opcode==30:
            self.status.setText(_tr('Separated into Play animation, Show text and back-to-rest. In game the text may now appear one tick earlier.'))

    def _snd(self):
        """TOMBA2.SND: edited if the SFX tab has it, else beside TOMBA2.DAT
        (an opened game folder), else out of the attached disc."""
        window=self.panel.window();store=getattr(window,'snd_edits',None)
        if store and store.loaded():return store.rebuild()
        beside=Path(self.panel.scene.dat_path).with_name('TOMBA2.SND')
        if beside.is_file():return beside.read_bytes()
        image=getattr(window,'current_iso_path',None)
        if not image:raise ValueError(_tr('TOMBA2.SND was not found; attach the source disc to preview audio.'))
        from formats.audio.voice import extract_file
        return extract_file(image,'TOMBA2.SND')

    def _separate_all(self,nodes):
        """Every text + gesture row that splits exactly becomes Play animation / Show text / back to rest,
        as the page opens. The original page is taken after this, so nothing is rewritten until you edit."""
        if not script.writable():return
        row=0
        while row<len(nodes):
            if nodes[row].opcode==1:
                try:
                    row+=len(script.split_presentation(nodes,row));continue
                except ValueError:pass
            row+=1

    def split_page(self):
        nodes=self.drafts.get(self.active)
        if not nodes:return
        self.store_operands();self.remember()
        done=skipped=0;row=0
        while row<len(nodes):
            if nodes[row].opcode==1:
                try:
                    row+=len(script.split_presentation(nodes,row));done+=1;continue
                except ValueError:skipped+=1
            row+=1
        if not done:self._undo.pop();self._undo_state()
        keep=self.selected or 0;self.selected=None;self.populate(keep)
        self.status.setText(_tr('Separated {0} text + gesture action(s)').format(done)+(_tr('; {0} kept together (branch form, mid-line rest or another actor).').format(skipped) if skipped else '.'))

    def play_music(self):
        if self.selected is None:return
        self.store_operands();c=self.drafts[self.active][self.selected]
        if c.opcode!=11 or not c.operands[0]:return
        if getattr(self,'music_job',None) and self.music_job.isRunning():return
        try:
            snd=self._snd()
        except Exception as exc:
            self.status.setText(str(exc));return
        self.status.setText(_tr('Rendering the music cue…'));self.music_button.setEnabled(False)
        job=MusicDecode(snd,Path(self.panel.scene.overlay_path).stem,self.overlay,c.operands[1],self)
        job.key=(self.active,self.selected)
        self.music_job=job;job.decoded.connect(self._music_decoded);job.start()

    def _music_decoded(self,result):
        wav,note=result
        self.music_button.setEnabled(True);self.status.setText(note)
        if wav is None or getattr(self.music_job,'key',None)!=(self.active,self.selected):return
        self.audio.setVolume(1.);self.player.setLoops(1)
        self.voice_buffer=QBuffer(self);self.voice_buffer.setData(QByteArray(wav))
        self.voice_buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.player.setSourceDevice(self.voice_buffer);self.player.play()

    def stop_preview(self):
        self.block_player.stop();self.viewport.reset()

    def delete(self):
        row=self.selected
        self._edit(lambda:script.delete(self.drafts[self.active],row),row)

    def move(self,delta):
        row=self.selected
        if row is None:return
        top=row if delta>0 else row-1
        self._edit(lambda:script.move_down(self.drafts[self.active],top),row+delta)

    def revert_page(self):
        if self.active in self.originals:
            self.remember()
            self.drafts[self.active]=deepcopy(self.originals[self.active]);self.selected=None;self.populate(0)

    def load_bank(self):
        if self.bank is not None:return
        from formats.text import txtd
        scene=self.panel.scene
        where=scene.by_id.get(13)
        if where is None:raise ValueError(_tr('This area has no native dialogue bank in slot 13.'))
        self.bank_address=scene.dat_start+where[0]
        window=self.panel.window()
        pending=getattr(window,'pending_txtd_edits',{}).get(self.bank_address)
        self.bank=deepcopy(pending['data']) if pending else txtd.preview(scene.dat_path,self.bank_address,verbose=False)
        self.bank_original=deepcopy(self.bank)

    def choose_text(self,index):
        self.linked_entry=None
        choice=self.text_choices.itemData(index)
        self.text_preview.blockSignals(True)
        if choice is None:
            self.text_preview.clear();self.text_preview.setReadOnly(True);self.play_voice.setEnabled(False)
        else:
            self.linked_entry=self.bank['entries'][self.linked_master]['entries'][choice]
            # Display only: the Show Text window (double-click) edits it.
            self.text_preview.setPlainText(self.linked_entry['text']);self.text_preview.setReadOnly(True)
            from formats.text import voice_link
            self.play_voice.setEnabled(voice_link.has_voice(self.linked_entry))
        self.text_preview.blockSignals(False)

    def edit_text(self):
        if self.linked_entry is not None:
            # One undo step per line edited, not per keystroke.
            if self._text_session is not id(self.linked_entry):
                self.remember();self._text_session=id(self.linked_entry)
            self.linked_entry['text']=self.text_preview.toPlainText()

    def decode_voice(self):
        if self.voice_job and self.voice_job.isRunning():return
        self.store_operands()
        command=self.drafts[self.active][self.selected] if self.selected is not None else None
        resident=command is not None and command.opcode==47
        if self.linked_entry is None and not resident:return
        image=getattr(self.panel.window(),'current_iso_path',None)
        if not image:
            self.status.setText(_tr('Attach the source disc to preview this voice line.'));return
        self.play_voice.setEnabled(False);self.status.setText(_tr('Decoding the linked voice…'))
        self.audio.setVolume(1.)
        job=(ResidentVoiceDecode(self.exe,image,command.operands[1],self.panel) if resident else
             VoiceDecode(image,self.panel.scene.overlay_path,self.bank['entries'],self.linked_master,
                        deepcopy(self.linked_entry),self.panel))
        generation=self.preview_generation
        # A bound slot, not a lambda: Qt drops it if this window is gone
        # by the time the decode finishes.
        job.generation=generation
        self.voice_job=job;job.decoded.connect(self._voice_decoded);job.start()

    def _voice_decoded(self,result):
        job=self.voice_job
        self.voice_ready(result,getattr(job,'generation',None))

    def voice_ready(self,result,generation=None):
        if generation is not None and generation!=self.preview_generation:return
        if not self.isVisible():return
        samples,rate,note=result;self.status.setText(note)
        self.play_voice.setEnabled(self.linked_entry is not None)
        if samples is None:return
        from formats.audio.xa import wav_bytes,wav_bytes_raw
        # Sound effects arrive as a stereo (n, 2) array, voices as a list.
        data=wav_bytes_raw(samples.tobytes(),rate,2) if getattr(samples,'ndim',1)==2 else wav_bytes(samples,rate,1)
        # An endless sound is a seamless loop: repeat it until something else.
        self.player.setLoops(QMediaPlayer.Loops.Infinite if getattr(samples,'forever',False) else 1)
        self.voice_buffer=QBuffer(self);self.voice_buffer.setData(QByteArray(data))
        self.voice_buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self.player.setSourceDevice(self.voice_buffer);self.player.play()

    def play_sound(self):
        if self.selected is None:return
        self.store_operands();c=self.drafts[self.active][self.selected]
        try:
            from game.event_preview import sound_samples
            snd=self._snd()
            samples,rate,note=sound_samples(self.exe,self.overlay,snd,self.panel.scene.area_index,*c.operands[:3])
            self.audio.setVolume(1.)
            self.voice_ready((samples,rate,note))
        except Exception as exc:self.status.setText(str(exc))

    def _animation_key_of(self,command):
        return (command.opcode,tuple(command.operands),self.bindings[self.active].animations)

    def preview_model_action(self):
        if self.selected is None:
            self.preview_tabs.setCurrentWidget(self.both_tab)
            self.show_model_parts(None);return
        self.store_operands();command=self.drafts[self.active][self.selected]
        self.preview_tabs.setCurrentWidget(self.both_tab)
        if command.opcode not in ANIMATION_OPS:
            self.show_model_parts(None);return
        zippo=self.zippo_animation_of(command)
        if zippo is not None:
            # Zippo's animation, on Zippo's own model (area file 16).
            self.model_note.setText(_tr('Initialising Zippo’s animation {0}…').format(zippo))
            note=_tr('Zippo animation {0} (area file 16, conversation table 0x8001B860)').format(zippo)
            self._with_frames('zippo',zippo,lambda r:self.animation_ready((r[0],_tr('{0}: {1} ticks at 30 Hz').format(note, len(r[0])),r[1])),
                              viewport=False)
            return
        key=self._animation_key_of(command)
        cached=getattr(self,'_animation_cache',{}).get(key)
        if cached is not None:
            self.animation_ready(cached);return
        if self.animation_job and self.animation_job.isRunning():
            # Plays as soon as it is ready, if this action is still selected.
            self.model_note.setText(_tr('Still initialising the entity’s native animation - it plays when ready.'))
            return
        self.preview_model_button.setEnabled(False);self.model_note.setText(_tr('Initialising the selected entity’s native animation…'))
        job=AnimationDecode(self.panel.scene,self.instance,command,self.panel,self.bindings[self.active].animations)
        job.key=key
        self.animation_job=job;job.decoded.connect(self._animation_decoded);job.start()

    def _animation_decoded(self,result):
        """Cache every result; play it if its action is (still) selected."""
        job=self.animation_job;key=getattr(job,'key',None)
        self.preview_model_button.setEnabled(True)
        frames,note=result[:2]
        if frames and key is not None:
            self._animation_cache=getattr(self,'_animation_cache',{});self._animation_cache[key]=result
        nodes=self.drafts.get(self.active,())
        current=nodes[self.selected] if self.selected is not None and self.selected<len(nodes) else None
        if current is not None and current.opcode in ANIMATION_OPS and self._animation_key_of(current)==key:
            self.animation_ready(result)

    def animation_ready(self,result,generation=None):
        self.preview_model_button.setEnabled(True)
        if not self.isVisible():return
        frames,note,loop=(tuple(result)+(None,))[:3];self.model_note.setText(note)
        if not frames:return
        self.animation_frames=frames;self.animation_tick=0;self.animation_loop=loop;self.animation_kind='actor'
        self.show_model_parts(frames[0],frame=True);self.animation_timer.start()

    def preview_tomba_animation(self):
        """The command's Tomba animation, on Tomba's model."""
        if self.selected is None:return
        self.store_operands();c=self.drafts[self.active][self.selected]
        if c.opcode not in TOMBA_OPS:return
        self.preview_tabs.setCurrentWidget(self.both_tab)
        animation=c.operands[1] if c.opcode==55 else c.operands[2]
        if animation<0:self.model_note.setText(_tr('Tomba animation is chosen at runtime.'));return
        cached=self._tomba_cache.get(animation)
        if cached is not None:self.tomba_ready(cached);return
        if self.tomba_job and self.tomba_job.isRunning():return
        self.tomba_button.setEnabled(False);self.model_note.setText(_tr('Posing Tomba…'))
        job=TombaDecode(self.panel.scene,animation,self);job.animation=animation
        self.tomba_job=job;job.decoded.connect(self._tomba_decoded);job.start()

    def _tomba_decoded(self,result):
        job=self.tomba_job;self.tomba_button.setEnabled(True)
        if not self.isVisible():return
        if isinstance(result,str):self.model_note.setText(result);return
        self._tomba_cache[job.animation]=result
        c=self.drafts[self.active][self.selected] if self.selected is not None else None
        if c is not None and c.opcode in TOMBA_OPS and job.animation==(c.operands[1] if c.opcode==55 else c.operands[2]):
            self.tomba_ready(result)

    def tomba_ready(self,result):
        self.animation_timer.stop()
        viewer=self._model_view()
        viewer.model_data=result['model'];viewer.hidden_groups=set(result['hidden'])
        viewer.pose_first_group=0;viewer.pose_spares=dict(result['spares'])
        viewer.pose=None;viewer.prepare_buffers()
        viewer.set_pose(result['frames'][0],result['pivots']);viewer.frame_model()
        self.sprite_preview.clear();self.model_note.setText(result['note'])
        self.animation_frames=result['frames'];self.animation_tick=0;self.animation_loop=result['loop']
        self.animation_kind='tomba';self._tomba_pivots=result['pivots']
        self.animation_timer.start()

    def _model_view(self):
        if not self._vram_set:
            self.model_viewer.set_vram(self.panel.viewer.vram_raw_bytes,self.panel.viewer.vram_qimage)
            self._vram_set=True
        return self.model_viewer

    def advance_animation(self):
        if not self.animation_frames:return
        # Once, like every other preview - unless Autoplay is on and the
        # clip loops, when it plays on from its loop point as in game.
        if self.animation_tick+1>=len(self.animation_frames):
            if self.autoplay.isChecked() and self.animation_loop is not None:self.animation_tick=self.animation_loop
            else:self.animation_timer.stop();return
        else:self.animation_tick+=1
        frame=self.animation_frames[self.animation_tick]
        if self.animation_kind=='tomba':self.model_viewer.set_pose(frame,self._tomba_pivots)
        else:self.show_model_parts(frame,frame=False)

    def _entity_model(self,parts,face_front=False,origin=None,yaw=None,angle=None):
        """The entity alone as a model (posed by `parts` if given), or None.
        `face_front` turns it to game yaw 0 whatever way it was facing.
        `origin` / `yaw` pose it about another actor's spot (Zippo's), `angle`
        turns the instance by a fixed number of degrees."""
        from gui.level.level_scene import LevelScene
        from game.actor_sim import Posed
        from copy import copy
        import numpy as np
        selected=copy(self.instance)
        selected.follow=None;selected.flip=None;selected.flip_frames=()
        if parts is not None:
            from game.actor_assembly import degrees_to_units
            posed=Posed(self.instance.label,_tr('Native animation preview'),parts,[],
                        np.array(self.instance.game_position if origin is None else origin,dtype=float),
                        degrees_to_units(self.instance.angle) if yaw is None else yaw)
            selected.assembly=posed;selected.sources=posed.sources
        if face_front:
            found=baked_facing(getattr(selected,'assembly',None))
            if found is not None:selected.angle=((found[0]-found[1])&0xfff)*360/4096
        if angle is not None:selected.angle=angle
        selected.index=0
        try:
            scene=LevelScene();scene.__dict__.update(self.panel.scene.__dict__)
            scene.instances=[selected];scene.__dict__.pop('_built_model',None)
            model=scene.build();model['vertices']=scene.positions(model).tolist()
        except Exception:return None
        return model if len(model['vertices']) else None

    def show_model_parts(self,parts,frame=True):
        from gui.level.level_scene import LevelScene,Instance
        from game.actor_sim import Posed
        from formats.models.smst_viewer import SMSTViewer
        from copy import copy
        import numpy as np
        selected=copy(self.instance)
        selected.follow=None;selected.flip=None;selected.flip_frames=()
        if parts is not None:
            from game.actor_assembly import degrees_to_units
            posed=Posed(self.instance.label,_tr('Native animation preview'),parts,[],np.array(self.instance.game_position),degrees_to_units(self.instance.angle))
            selected.assembly=posed;selected.sources=posed.sources
        # Seen from the front: the facing the game baked in is undone, once
        # per clip (from its first frame) so a turning root does not jitter.
        found=baked_facing(getattr(selected,'assembly',None))
        if frame or getattr(self,'_model_face',None) is None:
            self._model_face=None if found is None else (found[0]-found[1])&0xfff
        if self._model_face is not None and found is not None:selected.angle=self._model_face*360/4096
        selected.index=0
        scene=LevelScene();scene.__dict__.update(self.panel.scene.__dict__)
        scene.instances=[selected];scene.__dict__.pop('_built_model',None)
        model=scene.build();model['vertices']=scene.positions(model).tolist()
        if not len(model['vertices']):
            art=getattr(self.instance,'art',None)
            if art is not None and art.frames:
                from gui.level.pickup_sprites import SpriteBank,RESIDENT_SPRT_ID,AREA_SPRT_ID
                from PyQt6.QtGui import QImage,QPixmap
                owner=self.panel.scene
                where=owner.resident.get(RESIDENT_SPRT_ID) if art.resident else (owner.dat_start,owner.by_id.get(AREA_SPRT_ID))
                if where and where[1]:
                    start,(offset,size)=where
                    bank=SpriteBank(owner.dat_path,start,offset,size,self.panel.viewer.vram_raw_bytes)
                    made=bank.image(art.frames[0].frame,art.clut if art.recolored else None)
                    if made:
                        image=made[0].convert('RGBA');raw=image.tobytes()
                        qt=QImage(raw,image.width,image.height,QImage.Format.Format_RGBA8888).copy()
                        self.sprite_preview.setPixmap(QPixmap.fromImage(qt).scaled(256,256,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.FastTransformation))
                        self.model_note.setText(_tr('This entity uses native sprite artwork. The first authored frame is shown.'));return
            self.model_note.setText(_tr('This entity has no resolved model geometry. Its native code remains available.'));return
        self.sprite_preview.clear()
        self._model_view()
        if frame:self.animation_kind='actor'
        self.model_viewer.pose=None;self.model_viewer.pose_spares={}
        self.model_viewer.model_data=model;self.model_viewer.hidden_groups=set()
        self.model_viewer.prepare_buffers()
        if frame:self.model_viewer.frame_model(heading=self.AVATAR_HEADING)
        self.model_viewer.update()

    def done(self,result):
        self.block_player.stop();self.viewport.reset()
        self.preview_generation+=1
        self.animation_timer.stop();self.player.stop();super().done(result)

    def has_changes(self):
        self.store_operands()
        return (any(nodes!=self.originals.get(page) for page,nodes in self.drafts.items())
                or (self.bank is not None and self.bank!=getattr(self,'bank_original',self.bank)))

    def ok(self):
        if not self.has_changes():self.accept()
        else:self.apply(close=True)

    def apply(self,close=True):
        if not script.writable():
            self.status.setText(_tr('Event writing needs free RAM measured for this version of the game, and it has not been.'));return
        if not self.shared.isChecked():
            # A page belongs to every NPC that loads it, so writing it changes them all: ask, rather than a greyed button.
            if QMessageBox.question(self,_tr('Write the changes'),_tr('These pages are shared with every NPC that runs the same script, '
                                    'so the changes apply to all of them. Write them?'))!=QMessageBox.StandardButton.Yes:return
            self.shared.setChecked(True)
        self.store_operands()
        data=self.overlay
        try:
            for page,nodes in self.drafts.items():
                if nodes==self.originals[page]:continue
                data=script.stage(self.exe,data,self.bindings[page],nodes)
            text_changed=self.bank is not None and self.bank!=self.bank_original
            if data==self.overlay and not text_changed:
                self.status.setText(_tr('No event changes to apply.'));return
            if text_changed:
                window=self.panel.window();scene=self.panel.scene
                if not hasattr(window,'pending_txtd_edits'):raise ValueError(_tr('The main text editor is unavailable.'))
                where=scene.by_id[13]
                locations=getattr(window,'address_locations',{}).get(self.bank_address)
                if not locations:raise ValueError(_tr('The native dialogue file has no verified archive location.'))
                current=window.pending_txtd_edits.get(self.bank_address)
                if current and current['data']!=self.bank_original:
                    raise ValueError(_tr('The dialogue changed in another editor. Reopen Events before applying.'))
            path=self.panel.scene.overlay_path
            if Path(path).read_bytes()!=self.overlay:raise ValueError(_tr('The area file changed. Close and reopen Events before applying.'))
            if data!=self.overlay:
                self.panel._placement_files.update(self.panel._write_placement_files({path:data}))
            self.panel.scene.overlay_data=data
            self.panel._scene_memory_cache.clear()
            if text_changed:
                viewer=getattr(window,'txtd_viewer',None)
                if viewer is not None:
                    viewer.stage_external_data(scene.dat_path,scene.dat_start,where[0],self.bank,locations)
                window.pending_txtd_edits[self.bank_address]={'kind':'txtd','id':13,'dat_start':scene.dat_start,
                    'offset':where[0],'data':self.bank,'locations':locations}
                window._set_txtd_tree_item_state(self.bank_address,'edited');window._refresh_edit_status()
        except (ValueError,OSError) as exc:
            QMessageBox.warning(self,_tr('Event changes were not applied'),str(exc));return
        if close:self.accept();return
        self.reload_pages(data)

    def reload_pages(self,data):
        """After Apply: read the pages back from what was written, so the
        editor shows (and later writes against) the new area file."""
        self.viewport.stop()
        self.overlay=data
        self.__dict__.pop('_flow',None);self.__dict__.pop('_conditions',None);self.__dict__.pop('_reaction_rows',None)
        self.__dict__.pop('_selectors',None);self.__dict__.pop('_messages',None)
        if self.bank is not None:self.bank_original=deepcopy(self.bank)
        page=self.active or 0
        try:
            bindings=script.discover(self.exe,self.overlay,self.native_handler) if self.native_handler else []
            bindings+=self._conversation_bindings(bindings)
        except (ValueError,IndexError) as exc:
            self.status.setText(_tr('Applied, but the pages could not be read back ({0}). Reopen Events.').format(exc));return
        self.bindings=bindings;self.drafts.clear();self.originals.clear()
        self._undo.clear();self._redo.clear();self._undo_state()
        self.active=None;self.selected=None
        self.pages.blockSignals(True)
        while self.pages.count():self.pages.removeTab(0)
        for n,binding in enumerate(bindings):self._add_page_tab(n,binding)
        if not bindings:self.pages.addTab(_tr('Handler'))
        page=min(page,self.pages.count()-1);self.pages.setCurrentIndex(page)
        self.pages.blockSignals(False)
        self._apply_page_filter(initial=True)
        self.page_changed(self._shown_page())
        self.status.setText(_tr('Applied. The pages show what was written.'))
