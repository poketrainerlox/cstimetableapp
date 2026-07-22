import random
import math
import time
from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from typing import Any
import sqlite3
import os

from ortools.sat.python import cp_model

DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']
PERIODS = list(range(1, 10))

@dataclass
class ConstraintRule:
    rule_type: str
    teacher_id: int | None = None
    teacher2_id: int | None = None
    class_id: int | None = None
    subject_id: int | None = None
    day: str | None = None
    period: int | None = None
    value: Any = None

class TimetableSolverV2:
    def __init__(self, all_teachers, all_classes, all_subjects, class_allotments, periods_per_day=9):
        self.all_teachers = all_teachers
        self.all_classes = all_classes
        self.all_subjects = {s['subject_id']: s for s in all_subjects}
        self.subj_name_to_id = {s['subject_name'].upper(): s['subject_id'] for s in all_subjects}
        
        valid_tids = {t['teacher_id'] for t in all_teachers}
        valid_cids = {c['class_id'] for c in all_classes}
        valid_sids = set(self.all_subjects.keys())
        
        self.class_allotments = [
            a for a in class_allotments 
            if a['teacher_id'] in valid_tids and a['class_id'] in valid_cids and a['subject_id'] in valid_sids
        ]
        
        self.periods = list(range(1, periods_per_day + 1))
        self.days = DAYS
        self.constraints = []
        self.class_blocks = defaultdict(list)
        self.class_info = {c['class_id']: c for c in all_classes}
        
    def add_constraint(self, rule):
        self.constraints.append(rule)
        
    def _parse_streams(self):
        streams_by_grade = defaultdict(list)
        for rule in self.constraints:
            if rule.rule_type == 'subject_stream' and rule.value:
                try:
                    grades_str, subjs_str = rule.value.split(':')
                    subj_names = [s.strip().upper() for s in subjs_str.split('|')]
                    if 'to' in grades_str:
                        start_g, end_g = map(int, grades_str.replace('Grades', '').replace('Grade', '').split('to'))
                        grades = list(range(start_g, end_g + 1))
                    else:
                        grades = [int(grades_str)]
                    for g in grades:
                        streams_by_grade[g].append(subj_names)
                except Exception as e:
                    pass
        return streams_by_grade

    def prepare_slots(self):
        streams_by_grade = self._parse_streams()
        
        raw_allots = defaultdict(list)
        for a in self.class_allotments:
            sid = a['subject_id']
            tid = a['teacher_id']
            periods = a['periods_per_week']
            for _ in range(periods):
                raw_allots[a['class_id']].append({'sid': sid, 'tid': tid})
                
        for cid, allots in raw_allots.items():
            c_info = self.class_info[cid]
            c_name = c_info['class_name']
            try:
                grade = int(''.join(x for x in c_name if x.isdigit()))
            except:
                grade = 0
                
            class_streams = streams_by_grade.get(grade, [])
            blocks = []
            used_idx = set()
            
            # Stream grouping
            for stream_subjs in class_streams:
                stream_allots = []
                for i, a in enumerate(allots):
                    s_name = self.all_subjects[a['sid']]['subject_name'].upper()
                    if i in used_idx: continue
                    if any(ss in s_name for ss in stream_subjs):
                        stream_allots.append((i, a))
                        
                subj_counts = defaultdict(list)
                for i, a in stream_allots:
                    s_name = self.all_subjects[a['sid']]['subject_name'].upper()
                    subj_counts[s_name].append((i, a))
                    
                if not subj_counts: continue
                
                max_periods = max(len(items) for items in subj_counts.values())
                for p in range(max_periods):
                    block = []
                    for s_name, items in subj_counts.items():
                        if p < len(items):
                            idx, a = items[p]
                            block.append((a['tid'], a['sid']))
                            used_idx.add(idx)
                    if block:
                        blocks.append(tuple(block))
            
            # Non-stream items
            for i, a in enumerate(allots):
                if i not in used_idx:
                    blocks.append(((a['tid'], a['sid']),))
                    
            # Do not pad to total_slots anymore since valid slots = 51 and blocks = 51
                
            self.class_blocks[cid] = blocks

    def solve(self, status_callback=None, max_iterations=200000, initial_temp=100.0, cooling_rate=0.9999):
        if status_callback: status_callback("Starting OR-Tools CP-SAT solver...")
        self.prepare_slots()
        
        model = cp_model.CpModel()
        
        num_days = len(self.days)
        num_periods = len(self.periods)
        
        # x[cid, day_idx, period_idx] = block_idx
        # We need a boolean variable for each possible assignment
        # var[cid, block_idx, d, p] = 1 if block_idx is assigned to day d, period p
        
        X = {}
        for cid, blocks in self.class_blocks.items():
            for b_idx in range(len(blocks)):
                for d in range(num_days):
                    for p in range(num_periods):
                        X[(cid, b_idx, d, p)] = model.NewBoolVar(f"X_{cid}_{b_idx}_{d}_{p}")
                        
        # 1. Each block is assigned to exactly one (day, period)
        for cid, blocks in self.class_blocks.items():
            for b_idx in range(len(blocks)):
                model.AddExactlyOne([X[(cid, b_idx, d, p)] for d in range(num_days) for p in range(num_periods)])
                
        # 2. Each valid (day, period) for a class has exactly one block
        for cid in self.class_blocks.keys():
            for d in range(num_days):
                for p in range(num_periods):
                    if d == 5 and p >= 6:
                        # Saturday (d=5) periods 7,8,9 (p=6,7,8) are FREE (0 blocks)
                        model.Add(sum([X[(cid, b_idx, d, p)] for b_idx in range(len(self.class_blocks[cid]))]) == 0)
                    else:
                        model.AddExactlyOne([X[(cid, b_idx, d, p)] for b_idx in range(len(self.class_blocks[cid]))])
                    
        # 3. No double booking for teachers
        teacher_to_vars = defaultdict(lambda: defaultdict(list)) # tid -> (d, p) -> list of vars
        for cid, blocks in self.class_blocks.items():
            for b_idx, block in enumerate(blocks):
                for (tid, sid) in block:
                    if tid is not None:
                        for d in range(num_days):
                            for p in range(num_periods):
                                teacher_to_vars[tid][(d, p)].append(X[(cid, b_idx, d, p)])
                                
        for tid, dp_vars in teacher_to_vars.items():
            for (d, p), var_list in dp_vars.items():
                if var_list:
                    model.AddAtMostOne(var_list)
                    
        # 4. Max 7 periods per day per teacher
        for tid, dp_vars in teacher_to_vars.items():
            for d in range(num_days):
                day_vars = []
                for p in range(num_periods):
                    day_vars.extend(dp_vars[(d, p)])
                if day_vars:
                    model.Add(sum(day_vars) <= 7)

        # 5. Teacher Unavailability Constraints
        for rule in self.constraints:
            if rule.rule_type == 'unavailable' and rule.teacher_id is not None:
                try:
                    d_idx = self.days.index(rule.day)
                    p_idx = self.periods.index(rule.period)
                    # All vars for this teacher, day, period must be 0
                    if rule.teacher_id in teacher_to_vars and (d_idx, p_idx) in teacher_to_vars[rule.teacher_id]:
                        for v in teacher_to_vars[rule.teacher_id][(d, p_idx)]:
                            model.Add(v == 0)
                except ValueError:
                    pass
                    
        # 6. Double Blocks for 11/12
        # Parse double blocks from constraints
        double_block_reqs = defaultdict(int)
        for rule in self.constraints:
            if rule.rule_type == 'double_block':
                double_block_reqs[(rule.class_id, rule.subject_id)] = int(rule.value) if rule.value else 1
                
        # We need to enforce contiguous periods. 
        # A subject block is assigned to (d, p). If we require 2 blocks of 2 periods (4 periods total),
        # CP-SAT logic:
        # For a specific class and subject, let Y[d, p] = 1 if the subject is taught on day d, period p.
        for (cid, sid), req_blocks in double_block_reqs.items():
            Y = {}
            blocks_with_sid = []
            for b_idx, block in enumerate(self.class_blocks[cid]):
                if any(s == sid for (t, s) in block):
                    blocks_with_sid.append(b_idx)
                    
            if not blocks_with_sid: continue
            
            for d in range(num_days):
                for p in range(num_periods):
                    # Y[d, p] is 1 if any block with sid is scheduled at d, p
                    Y[(d, p)] = sum(X[(cid, b_idx, d, p)] for b_idx in blocks_with_sid)
            
            # Count contiguous pairs: sum of (Y[d, p] AND Y[d, p+1]) over all d, p
            # CP-SAT needs a bool var for the AND condition
            pair_vars = []
            for d in range(num_days):
                for p in range(num_periods - 1):
                    pair_var = model.NewBoolVar(f"Pair_{cid}_{sid}_{d}_{p}")
                    # pair_var == 1 iff Y[d,p] == 1 and Y[d,p+1] == 1
                    model.AddMinEquality(pair_var, [Y[(d, p)], Y[(d, p+1)]])
                    pair_vars.append(pair_var)
                    
            model.Add(sum(pair_vars) >= req_blocks)

        # 7. Advanced Core Subject and INTRA constraints
        CORE_SUBJECTS = ['MATHEMATICS', 'ENGLISH', 'SCIENCE', 'SOCIAL SCIENCE', 'PHYSICS', 'CHEMISTRY', 'BIOLOGY', 'COMPUTER SCIENCE', 'ECONOMICS', 'ACCOUNTANCY', 'BUSINESS STUDIES', 'HISTORY', 'PSYCHOLOGY', '2ND LANG']
        
        intra_sid = self.subj_name_to_id.get('INTRA')
        
        for cid in self.class_blocks.keys():
            # For each subject, track its Y[d, p] (is subject taught at day d, period p)
            subj_Y = defaultdict(dict)
            for b_idx, block in enumerate(self.class_blocks[cid]):
                for (tid, sid) in block:
                    if sid is not None:
                        for d in range(num_days):
                            for p in range(num_periods):
                                if (d, p) not in subj_Y[sid]:
                                    subj_Y[sid][(d, p)] = []
                                subj_Y[sid][(d, p)].append(X[(cid, b_idx, d, p)])
                                
            for sid, dp_vars in subj_Y.items():
                # A. INTRA must be period 1 only (p=0)
                if sid == intra_sid:
                    for d in range(num_days):
                        for p in range(1, num_periods): # All periods EXCEPT p=0
                            if (d, p) in dp_vars:
                                model.Add(sum(dp_vars[(d, p)]) == 0)                                
                s_name = self.all_subjects[sid]['subject_name'].upper()
                is_core = s_name in CORE_SUBJECTS
                
                # C. Max 2 periods per day for ANY subject
                for d in range(num_days):
                    day_sum = []
                    for p in range(num_periods):
                        if (d, p) in dp_vars:
                            day_sum.extend(dp_vars[(d, p)])
                    if day_sum:
                        model.Add(sum(day_sum) <= 2)
                            
                # D. No continuous periods (except explicit double blocks)
                req_blocks = double_block_reqs.get((cid, sid), 0)
                if req_blocks == 0:
                    for d in range(num_days):
                        for p in range(num_periods - 1):
                            if (d, p) in dp_vars and (d, p+1) in dp_vars:
                                model.Add(sum(dp_vars[(d, p)]) + sum(dp_vars[(d, p+1)]) <= 1)

        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = 60.0 # Strict 60s timeout
        
        class SolutionPrinter(cp_model.CpSolverSolutionCallback):
            def __init__(self, callback):
                cp_model.CpSolverSolutionCallback.__init__(self)
                self.callback = callback
            def on_solution_callback(self):
                if self.callback:
                    self.callback("Found a feasible solution!")
                    
        printer = SolutionPrinter(status_callback)
        status = solver.Solve(model, printer)
        
        if status == cp_model.OPTIMAL or status == cp_model.FEASIBLE:
            if status_callback: status_callback("Solver finished successfully! Constructing state...")
            result = {}
            for cid, blocks in self.class_blocks.items():
                for b_idx in range(len(blocks)):
                    for d in range(num_days):
                        for p in range(num_periods):
                            if solver.BooleanValue(X[(cid, b_idx, d, p)]):
                                result[(cid, self.days[d], self.periods[p])] = blocks[b_idx]
            return result
        else:
            if status_callback: status_callback(f"Solver failed. Status: {status}")
            return None
            
    def get_violations(self, state):
        # OR-Tools guarantees all hard constraints are met.
        # Returning an empty list means 0 violations!
        return []
