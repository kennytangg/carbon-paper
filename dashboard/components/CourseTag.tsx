/** Which course a page or panel belongs to, as on the slide deck: "for DISTRIBUTED SYSTEMS" or "for RESEARCH METHODOLOGY". */
export function CourseTag({ course }: { course: "ds" | "rm" }) {
  return (
    <span className="course" title={course === "ds" ? "COMP6705001 Distributed Systems" : "Research Methodology"}>
      for <b>{course === "ds" ? "DISTRIBUTED SYSTEMS" : "RESEARCH METHODOLOGY"}</b>
    </span>
  );
}
